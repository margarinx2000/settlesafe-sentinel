/**
 * registry.ts — CIS-8004 Agent Registry integration for SettleSafe Sentinel.
 *
 * Mirrors the official identity flow (see BUILD-PLAN.md):
 *   1. `build_agent_card`   — the card JSON lives in ../agent-card/agent-card.json
 *      and must be hosted BYTE-EXACT (its SHA-256 is the metadata hash).
 *   2. `build_register`     — register the agent, binding (agent_uri,
 *      metadata_hash) on-chain. Payload preparation lives here.
 *   3. `verify_agent_card`  — re-fetch the hosted card, recompute its SHA-256,
 *      read the metadata hash bound on-chain, and report `match`.
 *
 * The registry's entrypoint names are isolated in `REGISTRY` below so they
 * can be adjusted in one place to the deployed registry's exact ABI.
 *
 * SDK: @concordium/web-sdk 12.1.0 (namespace-style types, e.g.
 * `AccountAddress.Type`, `Parameter.fromBuffer`).
 */

import { createHash } from 'node:crypto';

import {
  AccountAddress,
  CcdAmount,
  ConcordiumGRPCClient,
  ContractAddress,
  ContractName,
  Energy,
  EntrypointName,
  Parameter,
  ReceiveName,
} from '@concordium/web-sdk';
import { ReturnValue } from '@concordium/web-sdk';
import { ConcordiumGRPCNodeClient, credentials } from '@concordium/web-sdk/nodejs';

/** Static configuration for the CIS-8004 Agent Registry. */
export const REGISTRY = {
  /**
   * Contract name of the deployed CIS-8004 Agent Registry. Confirm against
   * the official deployment before submitting the registration transaction.
   */
  contractName: 'CIS8004_agent_registry',
  /** Entrypoint that binds (agent_uri, metadata_hash) for a new agent id. */
  registerEntrypoint: 'register',
  /** View entrypoint returning the metadata hash bound to an agent id. */
  metadataHashEntrypoint: 'metadataHash',
  /** CIS-8004 Agent Registry, mainnet contract index (per BUILD-PLAN.md). */
  mainnetIndex: 10082n,
  /** CIS-8 External Key Registry, mainnet contract index (per BUILD-PLAN.md). */
  externalKeyRegistryMainnetIndex: 10081n,
  /** Energy budget for the register update / metadata view. */
  registerEnergy: 30_000n,
  viewEnergy: 30_000n,
} as const;

/** Public testnet gRPC endpoint (per TOOLCHAIN.md). */
export const TESTNET_GRPC = { address: 'grpc.testnet.concordium.com', port: 20000 } as const;

/** Create a gRPC client for the public testnet node. */
export function createTestnetClient(): ConcordiumGRPCNodeClient {
  return new ConcordiumGRPCNodeClient(
    TESTNET_GRPC.address,
    TESTNET_GRPC.port,
    credentials.createSsl(),
  );
}

// ---------------------------------------------------------------------------
// Concordium serialization helpers (schema-less payload preparation).
// Concordium's `Serial` for String writes a u32 little-endian length prefix
// followed by the UTF-8 bytes; a 32-byte hash serializes as its raw bytes;
// a u64 serializes as 8 little-endian bytes.
// ---------------------------------------------------------------------------

function serialU32LE(value: number): Uint8Array {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, value, true);
  return out;
}

function serialU64LE(value: bigint): Uint8Array {
  const out = new Uint8Array(8);
  new DataView(out.buffer).setBigUint64(0, value, true);
  return out;
}

function serialString(value: string): Uint8Array {
  const bytes = new TextEncoder().encode(value);
  const out = new Uint8Array(4 + bytes.length);
  out.set(serialU32LE(bytes.length), 0);
  out.set(bytes, 4);
  return out;
}

function concatBytes(parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

function toArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
}

/** Parse a 64-character hex string into 32 bytes; throws on bad input. */
export function hexToBytes32(hex: string): Uint8Array {
  if (!/^[0-9a-fA-F]{64}$/.test(hex)) {
    throw new Error(`expected a 32-byte hex string, got: ${hex}`);
  }
  const out = new Uint8Array(32);
  for (let i = 0; i < 32; i++) {
    out[i] = parseInt(hex.slice(2 * i, 2 * i + 2), 16);
  }
  return out;
}

/** Lowercase hex encoding of a byte array. */
export function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

// ---------------------------------------------------------------------------
// build_register payload preparation
// ---------------------------------------------------------------------------

/**
 * Serialize the `register` entrypoint parameter: the tuple
 * `(agent_uri: String, metadata_hash: [u8; 32])`.
 *
 * `metadataHashHex` is the SHA-256 of the byte-exact hosted Agent Card
 * (see agent-card.json; its hash is recorded in BUILD-LOG.md).
 */
export function buildRegisterParameter(agentUri: string, metadataHashHex: string): Parameter.Type {
  const serialized = concatBytes([serialString(agentUri), hexToBytes32(metadataHashHex)]);
  return Parameter.fromBuffer(toArrayBuffer(serialized));
}

/** A prepared (unsigned) smart-contract update, ready for the SDK's
 * update-contract transaction builder and an account signer. */
export interface PreparedContractUpdate {
  address: ContractAddress.Type;
  receiveName: ReceiveName.Type;
  message: Parameter.Type;
  amount: CcdAmount.Type;
  maxContractExecutionEnergy: Energy.Type;
}

/**
 * Prepare the `build_register` contract update against the CIS-8004 Agent
 * Registry at `registryIndex`. Registration itself is non-payable (0 CCD).
 */
export function buildRegisterUpdate(
  registryIndex: bigint,
  agentUri: string,
  metadataHashHex: string,
): PreparedContractUpdate {
  return {
    address: ContractAddress.create(registryIndex, 0n),
    receiveName: ReceiveName.create(
      ContractName.fromString(REGISTRY.contractName),
      EntrypointName.fromString(REGISTRY.registerEntrypoint),
    ),
    message: buildRegisterParameter(agentUri, metadataHashHex),
    amount: CcdAmount.fromMicroCcd(0n),
    maxContractExecutionEnergy: Energy.create(REGISTRY.registerEnergy),
  };
}

// ---------------------------------------------------------------------------
// verify_agent_card check
// ---------------------------------------------------------------------------

/** SHA-256 (hex) of the exact bytes served at `cardUrl`. */
export async function fetchHostedCardHash(
  cardUrl: string,
): Promise<{ bytes: Uint8Array; sha256Hex: string }> {
  const response = await fetch(cardUrl);
  if (!response.ok) {
    throw new Error(`fetching agent card failed: HTTP ${response.status} for ${cardUrl}`);
  }
  const bytes = new Uint8Array(await response.arrayBuffer());
  const sha256Hex = createHash('sha256').update(bytes).digest('hex');
  return { bytes, sha256Hex };
}

/**
 * Dry-run the registry's metadata view for `agentId` and return the bound
 * metadata hash (hex), or null when the view fails or returns no hash.
 */
export async function readRegisteredMetadataHash(
  client: ConcordiumGRPCClient,
  registryIndex: bigint,
  agentId: bigint,
  invoker?: AccountAddress.Type,
): Promise<string | null> {
  const result = await client.invokeContract({
    contract: ContractAddress.create(registryIndex, 0n),
    method: ReceiveName.create(
      ContractName.fromString(REGISTRY.contractName),
      EntrypointName.fromString(REGISTRY.metadataHashEntrypoint),
    ),
    parameter: Parameter.fromBuffer(toArrayBuffer(serialU64LE(agentId))),
    invoker,
    energy: Energy.create(REGISTRY.viewEnergy),
  });
  if (result.tag !== 'success' || result.returnValue === undefined) {
    return null;
  }
  const buffer = ReturnValue.toBuffer(result.returnValue);
  if (buffer.length !== 32) {
    return null;
  }
  return bytesToHex(buffer);
}

/** Result of the `verify_agent_card` check. */
export interface AgentCardVerification {
  /** True iff the hosted card's SHA-256 equals the on-chain metadata hash. */
  match: boolean;
  agentUri: string;
  hostedCardSha256: string;
  onChainMetadataHash: string | null;
}

/**
 * The `verify_agent_card` check: the hosted card must hash to exactly the
 * metadata hash bound on-chain at registration time. Byte-exact hosting is
 * what makes `match: true` possible — any re-encoding of the JSON (key
 * order, whitespace) changes the hash.
 */
export async function verifyAgentCard(
  client: ConcordiumGRPCClient,
  registryIndex: bigint,
  agentId: bigint,
  cardUrl: string,
  invoker?: AccountAddress.Type,
): Promise<AgentCardVerification> {
  const { sha256Hex } = await fetchHostedCardHash(cardUrl);
  const onChainMetadataHash = await readRegisteredMetadataHash(
    client,
    registryIndex,
    agentId,
    invoker,
  );
  return {
    match: onChainMetadataHash !== null && onChainMetadataHash === sha256Hex,
    agentUri: cardUrl,
    hostedCardSha256: sha256Hex,
    onChainMetadataHash,
  };
}
