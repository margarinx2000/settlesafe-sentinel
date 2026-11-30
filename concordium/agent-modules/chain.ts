/**
 * chain.ts — Concordium chain operations for the Sentinel agent runtime.
 *
 * Everything the server and the proof driver need on testnet:
 *   - escrow job lifecycle on instance 13189 (create / fund / deliver /
 *     release / viewJob / audit anchor), driven through the module schemas
 *     extracted in phase 2 (`build/contract/dist/schema.bin`);
 *   - CIS-2 balance reads on the test token (index 13184);
 *   - the CIS-8004 registry gate: `agentOf` existence + bound metadata
 *     hash + hosted-card hash recomputation.
 *
 * Transport is the native gRPC client (Route 1/3 in CONNECTIVITY.md —
 * @grpc/grpc-js honours this VM's proxy env vars, so the public testnet
 * endpoint is reachable directly with TLS).
 *
 * Registry view layout note: a live probe (30 Nov 2026) showed `agentOf`
 * returns an Option-wrapped `AgentView` — byte 0 is the Option tag
 * (`0x00` = no such agent, returned with invoke tag `success`), followed
 * by (token_id, owner_account, agent_uri, metadata_hash, …). The parser
 * below follows that observed layout; `registry.ts`'s older offset walk
 * predates the probe and is not used for the gate.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

import {
  AccountAddress,
  CcdAmount,
  ContractAddress,
  ContractName,
  Energy,
  EntrypointName,
  Parameter,
  ReceiveName,
  ReturnValue,
  TransactionExpiry,
  deserializeReceiveReturnValue,
  serializeUpdateContractParameters,
  type AccountSigner,
  type ConcordiumGRPCClient,
} from '@concordium/web-sdk';
import { ConcordiumGRPCNodeClient, credentials } from '@concordium/web-sdk/nodejs';
import { Transaction } from '@concordium/web-sdk/transactions';

import {
  ESCROW_CONTRACT_NAME,
  ESCROW_INDEX,
  ESCROW_TOKEN_ID_HEX,
  GRPC_HOST,
  GRPC_PORT,
  REGISTRY_INDEX,
  TOKEN_CONTRACT_NAME,
  TOKEN_INDEX,
  WORKSPACE_ROOT,
} from './config.js';
import { REGISTRY, bytesToHex } from './registry.js';

// ---------------------------------------------------------------------------
// Client + schemas
// ---------------------------------------------------------------------------

/** Create the native gRPC client for the public testnet node. */
export function createNodeClient(): ConcordiumGRPCNodeClient {
  return new ConcordiumGRPCNodeClient(GRPC_HOST, GRPC_PORT, credentials.createSsl());
}

function loadSchema(relativePath: string): ArrayBuffer {
  const bytes = readFileSync(join(WORKSPACE_ROOT, relativePath));
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

/** Escrow module schema (phase-2 extraction, BUILD-LOG §6.1). */
export function escrowSchema(): ArrayBuffer {
  return loadSchema(join('build', 'contract', 'dist', 'schema.bin'));
}

/** Token module schema (phase-2 extraction, BUILD-LOG §6.1). */
export function tokenSchema(): ArrayBuffer {
  return loadSchema(join('build', 'token-contract', 'dist', 'schema.bin'));
}

// ---------------------------------------------------------------------------
// Generic contract helpers
// ---------------------------------------------------------------------------

function serializeParam(
  schema: ArrayBuffer,
  contractName: string,
  entrypoint: string,
  json: unknown,
): Parameter.Type {
  return serializeUpdateContractParameters(
    ContractName.fromString(contractName),
    EntrypointName.fromString(entrypoint),
    json,
    schema,
    undefined,
    true,
  );
}

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

/** JSON.stringify that tolerates the BigInts inside chain summaries. */
export function stringifyChainValue(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) =>
    typeof v === 'bigint' ? v.toString() : v,
  );
}

/** Result of a submitted contract update. */
export interface SubmittedTx {
  txHash: string;
}

/**
 * Sign, submit and await finalization of a contract update; throws unless
 * the finalized outcome is `success`. Returns the transaction hash.
 */
export async function sendContractUpdate(
  client: ConcordiumGRPCClient,
  sender: { address: string; signer: AccountSigner },
  contractIndex: bigint,
  contractName: string,
  entrypoint: string,
  parameter: Parameter.Type,
  energy: bigint,
): Promise<SubmittedTx> {
  const senderAddress = AccountAddress.fromBase58(sender.address);
  const { nonce } = await client.getNextAccountNonce(senderAddress);
  const signable = Transaction.updateContract(
    {
      address: ContractAddress.create(contractIndex, 0n),
      amount: CcdAmount.fromMicroCcd(0n),
      receiveName: ReceiveName.create(
        ContractName.fromString(contractName),
        EntrypointName.fromString(entrypoint),
      ),
      message: parameter,
    },
    Energy.create(energy),
  )
    .addMetadata({
      sender: senderAddress,
      nonce,
      expiry: TransactionExpiry.futureMinutes(10),
    })
    .build();
  const finalized = await Transaction.signAndFinalize(signable, sender.signer);
  const txHash = await client.sendTransaction(finalized);
  const txHashHex = txHash.toString();
  await client.waitForTransactionFinalization(txHash);
  const status = await client.getBlockItemStatus(txHash);
  if (!status || status.status !== 'finalized') {
    throw new Error(`tx ${txHashHex} did not finalize (status: ${status?.status ?? 'unknown'})`);
  }
  // SDK 12 account-transaction summaries carry no `result` object: a
  // successful update is reported with its concrete `transactionType`
  // (e.g. 'update'), a failed one with `transactionType: 'failed'` plus
  // a `rejectReason`. (An earlier revision of this check looked for a
  // `result.outcome` field that does not exist and so reported every
  // successful transaction as failed — see BUILD-LOG §8.)
  const summary = status.outcome.summary as unknown as {
    transactionType?: string;
    rejectReason?: unknown;
  } | null;
  if (!summary || summary.transactionType === 'failed' || summary.rejectReason !== undefined) {
    throw new Error(
      `tx ${txHashHex} finalized without success: ` +
        stringifyChainValue(summary?.rejectReason ?? summary),
    );
  }
  return { txHash: txHashHex };
}

/** Dry-run a view entrypoint and deserialize its return value via schema. */
export async function invokeView<T>(
  client: ConcordiumGRPCClient,
  contractIndex: bigint,
  contractName: string,
  entrypoint: string,
  schema: ArrayBuffer,
  json: unknown,
  invoker?: AccountAddress.Type,
): Promise<T> {
  const result = await client.invokeContract({
    contract: ContractAddress.create(contractIndex, 0n),
    method: ReceiveName.create(
      ContractName.fromString(contractName),
      EntrypointName.fromString(entrypoint),
    ),
    parameter: serializeParam(schema, contractName, entrypoint, json),
    invoker,
    energy: Energy.create(100_000n),
  });
  if (result.tag === 'failure') {
    throw new Error(
      `invoke ${contractName}.${entrypoint} failed: ${JSON.stringify(result.reason)}`,
    );
  }
  if (result.returnValue === undefined) {
    throw new Error(`invoke ${contractName}.${entrypoint} returned no value`);
  }
  return deserializeReceiveReturnValue(
    toArrayBuffer(ReturnValue.toBuffer(result.returnValue)),
    schema,
    ContractName.fromString(contractName),
    EntrypointName.fromString(entrypoint),
  ) as T;
}

// ---------------------------------------------------------------------------
// Escrow operations (instance 13189)
// ---------------------------------------------------------------------------

/** Parameters of an escrow `create` call (schema-JSON shape). */
export interface CreateJobParams {
  seller: string;
  arbiter: string;
  amount: string;
  buyerAgentId: number;
  sellerAgentId: number;
  payWindowSecs: number;
  deliverWindowSecs: number;
  reviewWindowSecs: number;
}

/**
 * Predict the job id a `create` from `buyerAddress` would receive, by
 * dry-running the entrypoint (the id is state-derived and deterministic).
 */
export async function previewJobId(
  client: ConcordiumGRPCClient,
  buyerAddress: string,
  params: CreateJobParams,
): Promise<number> {
  const id = await invokeView<bigint | number>(
    client,
    ESCROW_INDEX,
    ESCROW_CONTRACT_NAME,
    'create',
    escrowSchema(),
    createParamJson(params),
    AccountAddress.fromBase58(buyerAddress),
  );
  return Number(id);
}

function createParamJson(params: CreateJobParams): Record<string, unknown> {
  return {
    seller: params.seller,
    arbiter: params.arbiter,
    token: { index: Number(TOKEN_INDEX), subindex: 0 },
    token_id: ESCROW_TOKEN_ID_HEX,
    amount: params.amount,
    buyer_agent_id: params.buyerAgentId,
    seller_agent_id: params.sellerAgentId,
    pay_window_secs: params.payWindowSecs,
    deliver_window_secs: params.deliverWindowSecs,
    review_window_secs: params.reviewWindowSecs,
  };
}

/** Create an escrow job as the buyer; returns the new job id + tx hash. */
export async function createJob(
  client: ConcordiumGRPCClient,
  buyer: { address: string; signer: AccountSigner },
  params: CreateJobParams,
): Promise<{ jobId: number; txHash: string }> {
  const jobId = await previewJobId(client, buyer.address, params);
  const { txHash } = await sendContractUpdate(
    client,
    buyer,
    ESCROW_INDEX,
    ESCROW_CONTRACT_NAME,
    'create',
    serializeParam(escrowSchema(), ESCROW_CONTRACT_NAME, 'create', createParamJson(params)),
    30_000n,
  );
  return { jobId, txHash };
}

/**
 * Fund a job: the buyer transfers the escrowed token amount to the escrow
 * contract with the job id as the hook's additional data (8 little-endian
 * bytes, hex-encoded in the schema JSON — BUILD-LOG §7.2).
 */
export async function fundJob(
  client: ConcordiumGRPCClient,
  buyer: { address: string; signer: AccountSigner },
  jobId: number,
  amount: string,
): Promise<SubmittedTx> {
  const jobIdLe = new Uint8Array(8);
  new DataView(jobIdLe.buffer).setBigUint64(0, BigInt(jobId), true);
  const transfer = [
    {
      token_id: ESCROW_TOKEN_ID_HEX,
      amount,
      from: { Account: [buyer.address] },
      to: {
        Contract: [{ index: Number(ESCROW_INDEX), subindex: 0 }, 'onReceivingCIS2'],
      },
      data: Buffer.from(jobIdLe).toString('hex'),
    },
  ];
  return sendContractUpdate(
    client,
    buyer,
    TOKEN_INDEX,
    TOKEN_CONTRACT_NAME,
    'transfer',
    serializeParam(tokenSchema(), TOKEN_CONTRACT_NAME, 'transfer', transfer),
    100_000n,
  );
}

/** Call a bare-u64 escrow entrypoint (deliver / release / …). */
export async function callJobEntrypoint(
  client: ConcordiumGRPCClient,
  sender: { address: string; signer: AccountSigner },
  entrypoint: 'deliver' | 'release',
  jobId: number,
): Promise<SubmittedTx> {
  return sendContractUpdate(
    client,
    sender,
    ESCROW_INDEX,
    ESCROW_CONTRACT_NAME,
    entrypoint,
    serializeParam(escrowSchema(), ESCROW_CONTRACT_NAME, entrypoint, jobId),
    30_000n,
  );
}

/** Escrow `Status` variants in the deployed contract's declaration order. */
const JOB_STATUSES = [
  'Created',
  'Funded',
  'Delivered',
  'Released',
  'Refunded',
  'Cancelled',
  'Disputed',
] as const;

/**
 * Read a job via the `viewJob` view.
 *
 * The return value is decoded MANUALLY from the raw bytes, not through
 * the phase-2 schema: that schema's `Status` enum order does not match
 * the deployed module (it renders a Funded job as "Created" — observed
 * live on job 3, whose raw status byte is 1 = Funded while the schema
 * deserializer reported `Created`). The byte layout below follows the
 * deployed contract's `Job` struct field order and was verified against
 * the known on-chain states of jobs 0–3.
 */
export async function viewJob(
  client: ConcordiumGRPCClient,
  jobId: number,
): Promise<Record<string, unknown>> {
  const paramBytes = new Uint8Array(8);
  new DataView(paramBytes.buffer).setBigUint64(0, BigInt(jobId), true);
  const result = await client.invokeContract({
    contract: ContractAddress.create(ESCROW_INDEX, 0n),
    method: ReceiveName.create(
      ContractName.fromString(ESCROW_CONTRACT_NAME),
      EntrypointName.fromString('viewJob'),
    ),
    parameter: Parameter.fromBuffer(toArrayBuffer(paramBytes)),
    energy: Energy.create(100_000n),
  });
  if (result.tag === 'failure') {
    throw new Error(`invoke viewJob(${jobId}) failed: ${stringifyChainValue(result.reason)}`);
  }
  if (result.returnValue === undefined) {
    throw new Error(`invoke viewJob(${jobId}) returned no value`);
  }
  const bytes = ReturnValue.toBuffer(result.returnValue);
  let offset = 0;
  const take = (n: number): Uint8Array => {
    const slice = bytes.slice(offset, offset + n);
    offset += n;
    return slice;
  };
  const readU64 = (): bigint => {
    const view = new DataView(bytes.buffer, bytes.byteOffset + offset, 8);
    offset += 8;
    return view.getBigUint64(0, true);
  };
  const readAccount = (): string =>
    AccountAddress.fromBuffer(toArrayBuffer(take(32))).toString();
  const readUlebAmount = (): string => {
    let value = 0n;
    let shift = 0n;
    for (;;) {
      const byte = bytes[offset];
      offset += 1;
      value |= BigInt(byte & 0x7f) << shift;
      if ((byte & 0x80) === 0) break;
      shift += 7n;
    }
    return value.toString();
  };
  const readStatus = (): string => JOB_STATUSES[bytes[offset++]] ?? 'Unknown';
  const readOptionalStatus = (): string | null => (bytes[offset++] === 0 ? null : readStatus());
  const readTimestamp = (): string => new Date(Number(readU64())).toISOString();
  const readOptionalTimestamp = (): string | null =>
    bytes[offset++] === 0 ? null : readTimestamp();

  const job: Record<string, unknown> = {
    buyer: readAccount(),
    seller: readAccount(),
    arbiter: readAccount(),
    token: { index: readU64().toString(), subindex: readU64().toString() },
    token_id: bytesToHex(take(take(1)[0])),
    amount: readUlebAmount(),
    status: readStatus(),
    status_before_dispute: readOptionalStatus(),
    pay_deadline: readTimestamp(),
    deliver_deadline: readTimestamp(),
    review_deadline: readOptionalTimestamp(),
    review_window_secs: readU64().toString(),
    buyer_agent_id: readU64().toString(),
    seller_agent_id: readU64().toString(),
  };
  if (offset !== bytes.length) {
    throw new Error(
      `viewJob(${jobId}) decode mismatch: consumed ${offset} of ${bytes.length} bytes`,
    );
  }
  return job;
}

/** Anchor an audit-entry hash for a job (operator-only entrypoint). */
export async function anchorAudit(
  client: ConcordiumGRPCClient,
  operator: { address: string; signer: AccountSigner },
  jobId: number,
  entryHashHex: string,
): Promise<SubmittedTx> {
  return sendContractUpdate(
    client,
    operator,
    ESCROW_INDEX,
    ESCROW_CONTRACT_NAME,
    'audit',
    serializeParam(escrowSchema(), ESCROW_CONTRACT_NAME, 'audit', {
      job_id: jobId,
      decision_hash: entryHashHex.toLowerCase(),
    }),
    30_000n,
  );
}

/** SSDT balance of an account (token index 13184, token id 0). */
export async function tokenBalanceOf(
  client: ConcordiumGRPCClient,
  account: string,
): Promise<string> {
  const balances = await invokeView<unknown[]>(
    client,
    TOKEN_INDEX,
    TOKEN_CONTRACT_NAME,
    'balanceOf',
    tokenSchema(),
    [{ address: { Account: [account] }, token_id: ESCROW_TOKEN_ID_HEX }],
  );
  return String(balances[0] ?? '0');
}

// ---------------------------------------------------------------------------
// CIS-8004 registry gate
// ---------------------------------------------------------------------------

/** Parsed subset of the registry's `AgentView`. */
export interface AgentViewInfo {
  agentId: bigint;
  ownerAccountHex: string;
  agentUri: string | null;
  metadataHash: string | null;
}

/**
 * Parse the Option-wrapped `AgentView` returned by `agentOf` (layout
 * established by live probe — see file header). Returns null for `None`.
 */
export function parseAgentView(view: Uint8Array): AgentViewInfo | null {
  if (view.length === 0 || view[0] === 0) return null;
  let offset = 1; // Option tag: Some
  // token_id: 1-byte length prefix + that many bytes (u64 LE).
  const idLength = view[offset];
  offset += 1;
  let agentId = 0n;
  for (let i = 0; i < idLength; i++) {
    agentId |= BigInt(view[offset + i]) << BigInt(8 * i);
  }
  offset += idLength;
  // owner_account: 32 bytes.
  const ownerAccountHex = bytesToHex(view.slice(offset, offset + 32));
  offset += 32;
  // agent_uri: OptionalString.
  let agentUri: string | null = null;
  const uriTag = view[offset];
  offset += 1;
  if (uriTag === 1) {
    const uriLength = new DataView(view.buffer, view.byteOffset + offset, 4).getUint32(0, true);
    offset += 4;
    agentUri = new TextDecoder().decode(view.slice(offset, offset + uriLength));
    offset += uriLength;
  }
  // metadata_hash: OptionalHash256.
  let metadataHash: string | null = null;
  const hashTag = view[offset];
  offset += 1;
  if (hashTag === 1) {
    metadataHash = bytesToHex(view.slice(offset, offset + 32));
  }
  return { agentId, ownerAccountHex, agentUri, metadataHash };
}

/** Raw `agentOf` lookup; null when the registry holds no such agent. */
export async function readAgent(
  client: ConcordiumGRPCClient,
  agentId: bigint,
): Promise<AgentViewInfo | null> {
  const idBytes = new Uint8Array(9);
  idBytes[0] = 8;
  new DataView(idBytes.buffer).setBigUint64(1, agentId, true);
  const result = await client.invokeContract({
    contract: ContractAddress.create(REGISTRY_INDEX, 0n),
    method: ReceiveName.create(
      ContractName.fromString(REGISTRY.contractName),
      EntrypointName.fromString(REGISTRY.agentOfEntrypoint),
    ),
    parameter: Parameter.fromBuffer(toArrayBuffer(idBytes)),
    energy: Energy.create(REGISTRY.viewEnergy),
  });
  if (result.tag !== 'success' || result.returnValue === undefined) {
    return null;
  }
  return parseAgentView(ReturnValue.toBuffer(result.returnValue));
}

/** Outcome of the registry gate for one counterparty. */
export interface GateCheck {
  agentId: number;
  registered: boolean;
  /** Machine-readable refusal reason when `registered` is false. */
  reason?: 'AGENT_NOT_FOUND' | 'AGENT_NO_CARD_BOUND' | 'AGENT_CARD_MISMATCH' | 'AGENT_CARD_UNREACHABLE';
  agentUri?: string | null;
  metadataHash?: string | null;
  /** True when the hosted card's SHA-256 was recomputed and matched. */
  cardVerified?: boolean;
}

/**
 * The Sentinel's registry gate for one agent id (DEPLOY-RUNBOOK §10.6):
 * the agent must exist in the CIS-8004 registry, have a metadata hash
 * bound, and — when it publishes a card URI — the hosted card's SHA-256
 * must equal the bound hash (the `verify_agent_card` check).
 */
export async function checkRegisteredAgent(
  client: ConcordiumGRPCClient,
  agentId: number,
): Promise<GateCheck> {
  const view = await readAgent(client, BigInt(agentId));
  if (view === null) {
    return { agentId, registered: false, reason: 'AGENT_NOT_FOUND' };
  }
  if (view.metadataHash === null) {
    return {
      agentId,
      registered: false,
      reason: 'AGENT_NO_CARD_BOUND',
      agentUri: view.agentUri,
      metadataHash: null,
    };
  }
  if (view.agentUri !== null) {
    let hostedHash: string;
    try {
      const response = await fetch(view.agentUri);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const bytes = new Uint8Array(await response.arrayBuffer());
      hostedHash = createHash('sha256').update(bytes).digest('hex');
    } catch {
      return {
        agentId,
        registered: false,
        reason: 'AGENT_CARD_UNREACHABLE',
        agentUri: view.agentUri,
        metadataHash: view.metadataHash,
      };
    }
    if (hostedHash !== view.metadataHash) {
      return {
        agentId,
        registered: false,
        reason: 'AGENT_CARD_MISMATCH',
        agentUri: view.agentUri,
        metadataHash: view.metadataHash,
      };
    }
    return {
      agentId,
      registered: true,
      agentUri: view.agentUri,
      metadataHash: view.metadataHash,
      cardVerified: true,
    };
  }
  return {
    agentId,
    registered: true,
    agentUri: null,
    metadataHash: view.metadataHash,
    cardVerified: false,
  };
}
