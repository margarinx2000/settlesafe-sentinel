/**
 * server.ts — the SettleSafe Sentinel HTTP runtime.
 *
 * Endpoints:
 *   POST /escrow/jobs      — x402-paid escrow hire (Concordium `exact`
 *                            scheme, testnet, `upfront` payment flow).
 *   GET  /escrow/jobs/:id  — unpaid read of a job's on-chain state.
 *   GET  /health           — liveness + configuration summary.
 *
 * Hire flow (DEPLOY-RUNBOOK §10.6 + §11):
 *   1. The request body is validated.
 *   2. REGISTRY GATE — both counterparties' CIS-8004 agent ids are
 *      checked against the registry (index 12802): the agent must exist,
 *      have an Agent Card hash bound, and the hosted card must hash to
 *      the bound value. A failure is refused with HTTP 403
 *      (`COUNTERPARTY_UNVERIFIED`) BEFORE any payment is demanded and
 *      before any escrow call — no money moves for a refused hire. The
 *      refusal is written to the hash-chained audit log. (It cannot be
 *      anchored on-chain: the escrow's `audit` entrypoint requires an
 *      existing job id, and a refused hire creates none — see
 *      BUILD-LOG §8.)
 *   3. x402 — an unpaid request gets HTTP 402 with Concordium payment
 *      requirements; the buyer's signed sponsored transaction is
 *      verified and SETTLED on-chain by the in-process facilitator
 *      (upfront flow) before any job exists, per runbook §11.
 *   4. Only then does the Sentinel create the escrow job on instance
 *      13189 and fund it via the CIS-2 transfer hook (§10.1–§10.2), and
 *      anchor the job-created audit entry on-chain (§10.4).
 *
 * The x402 service fee (native CCD, paid to the operator) and the escrow
 * principal (SSDT token, buyer → escrow contract) are two distinct flows
 * and are reported as such.
 *
 * Run:  npm run build && npm start        (from build/agent-modules)
 * Port: SENTINEL_PORT env, default 4021.
 */

import { createHash } from 'node:crypto';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';

import { AccountAddress } from '@concordium/web-sdk';
import {
  encodePaymentResponseHeader,
  x402HTTPResourceServer,
  type HTTPAdapter,
  type HTTPRequestContext,
  type HTTPResponseInstructions,
  type RoutesConfig,
} from '@x402/core/http';
import { x402ResourceServer } from '@x402/core/server';
import { CONCORDIUM_TESTNET_CAIP2, toConcordiumFacilitatorSigner } from '@x402/concordium';
import { ExactConcordiumScheme as FacilitatorExactScheme } from '@x402/concordium/exact/facilitator';
import { ExactConcordiumScheme as ServerExactScheme } from '@x402/concordium/exact/server';

import { AuditLog } from './audit.js';
import {
  anchorAudit,
  checkRegisteredAgent,
  createJob,
  createNodeClient,
  fundJob,
  viewJob,
} from './chain.js';
import {
  ESCROW_INDEX,
  GRPC_HOST,
  GRPC_PORT,
  PAYMENT_TIMEOUT_SECONDS,
  SERVER_AUDIT_LOG_PATH,
  SERVER_PORT,
  SERVICE_FEE_MICRO_CCD,
  TOKEN_INDEX,
} from './config.js';
import { LocalFacilitatorClient } from './facilitator.js';
import { loadRoleSigners, type RoleSigners } from './keys.js';
import type { CreateEscrowJobRequest } from './x402-client.js';

// ---------------------------------------------------------------------------
// HTTP plumbing
// ---------------------------------------------------------------------------

function sendJson(
  res: ServerResponse,
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
): void {
  const payload = JSON.stringify(body, (_key, v: unknown) =>
    typeof v === 'bigint' ? v.toString() : v,
  );
  res.writeHead(status, { 'content-type': 'application/json', ...headers });
  res.end(payload);
}

function writeInstructions(res: ServerResponse, instructions: HTTPResponseInstructions): void {
  const body =
    instructions.body === undefined
      ? undefined
      : typeof instructions.body === 'string'
        ? instructions.body
        : JSON.stringify(instructions.body);
  res.writeHead(instructions.status, instructions.headers);
  res.end(body);
}

async function readBody(req: IncomingMessage): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    chunks.push(chunk as Buffer);
  }
  return Buffer.concat(chunks).toString('utf8');
}

/** HTTPAdapter over a node:http request with an already-parsed JSON body. */
class NodeHttpAdapter implements HTTPAdapter {
  constructor(
    private readonly req: IncomingMessage,
    private readonly parsedBody: unknown,
    private readonly url: URL,
  ) {}

  getHeader(name: string): string | undefined {
    const value = this.req.headers[name.toLowerCase()];
    return Array.isArray(value) ? value[0] : value;
  }

  getMethod(): string {
    return this.req.method ?? 'GET';
  }

  getPath(): string {
    return this.url.pathname;
  }

  getUrl(): string {
    return this.url.toString();
  }

  getAcceptHeader(): string {
    return this.getHeader('accept') ?? '';
  }

  getUserAgent(): string {
    return this.getHeader('user-agent') ?? '';
  }

  getBody(): unknown {
    return this.parsedBody;
  }
}

// ---------------------------------------------------------------------------
// Request validation
// ---------------------------------------------------------------------------

function validateCreateRequest(body: unknown): string | null {
  if (typeof body !== 'object' || body === null) return 'BODY_NOT_OBJECT';
  const b = body as Partial<CreateEscrowJobRequest>;
  try {
    AccountAddress.fromBase58(b.seller ?? '');
  } catch {
    return 'SELLER_ADDRESS_INVALID';
  }
  if (b.tokenContractIndex !== Number(TOKEN_INDEX)) return 'TOKEN_CONTRACT_UNSUPPORTED';
  if (b.tokenId !== 0) return 'TOKEN_ID_UNSUPPORTED';
  if (typeof b.amount !== 'string' || !/^[1-9][0-9]*$/.test(b.amount)) return 'AMOUNT_INVALID';
  if (!Number.isInteger(b.buyerAgentId) || (b.buyerAgentId as number) < 0) {
    return 'BUYER_AGENT_ID_INVALID';
  }
  if (!Number.isInteger(b.sellerAgentId) || (b.sellerAgentId as number) < 0) {
    return 'SELLER_AGENT_ID_INVALID';
  }
  for (const window of [b.payWindowSecs, b.deliverWindowSecs, b.reviewWindowSecs]) {
    if (!Number.isInteger(window) || (window as number) <= 0) return 'WINDOW_INVALID';
  }
  return null;
}

/** Extract the variant name of a schema-JSON enum value, either shape. */
export function enumVariant(value: unknown): string {
  if (typeof value === 'string') return value;
  if (typeof value === 'object' && value !== null) {
    const keys = Object.keys(value as Record<string, unknown>);
    if (keys.length > 0) return keys[0];
  }
  return 'Unknown';
}

// ---------------------------------------------------------------------------
// Server assembly
// ---------------------------------------------------------------------------

export interface SentinelServer {
  port: number;
  close: () => Promise<void>;
}

/** Build and start the Sentinel HTTP server. */
export async function startSentinelServer(port: number = SERVER_PORT): Promise<SentinelServer> {
  const signers: RoleSigners = loadRoleSigners();
  const client = createNodeClient();
  const audit = await AuditLog.open(SERVER_AUDIT_LOG_PATH);

  // In-process facilitator: the operator sponsors and settles payments.
  const facilitatorSigner = toConcordiumFacilitatorSigner(
    signers.owner.address,
    signers.owner.privateKeyHex,
    { host: GRPC_HOST, port: GRPC_PORT, useTls: true, network: CONCORDIUM_TESTNET_CAIP2 },
  );
  const facilitatorScheme = new FacilitatorExactScheme({ signer: facilitatorSigner });
  const facilitatorClient = new LocalFacilitatorClient(facilitatorScheme, CONCORDIUM_TESTNET_CAIP2);

  const resourceServer = new x402ResourceServer(facilitatorClient).register(
    CONCORDIUM_TESTNET_CAIP2,
    new ServerExactScheme(),
  );
  const routes: RoutesConfig = {
    'POST /escrow/jobs': {
      accepts: {
        scheme: 'exact',
        payTo: signers.owner.address,
        price: { amount: SERVICE_FEE_MICRO_CCD, asset: 'CCD' },
        network: CONCORDIUM_TESTNET_CAIP2,
        maxTimeoutSeconds: PAYMENT_TIMEOUT_SECONDS,
        extra: { paymentFlow: 'upfront' },
      },
      description:
        'Hire the SettleSafe Sentinel: registry-gated creation and funding of an escrow job on Concordium testnet.',
      mimeType: 'application/json',
    },
  };
  const httpServer = new x402HTTPResourceServer(resourceServer, routes);
  await httpServer.initialize();

  /** Settled payments already turned into jobs (retry deduplication). */
  const settledJobs = new Map<string, Record<string, unknown>>();

  async function handleCreateJob(req: IncomingMessage, res: ServerResponse): Promise<void> {
    const raw = await readBody(req);
    let body: CreateEscrowJobRequest;
    try {
      body = JSON.parse(raw) as CreateEscrowJobRequest;
    } catch {
      return sendJson(res, 400, { error: 'INVALID_JSON' });
    }
    const validationError = validateCreateRequest(body);
    if (validationError) {
      return sendJson(res, 400, { error: validationError });
    }

    // -- Registry gate (§10.6): before payment, before any escrow call. --
    const [buyerGate, sellerGate] = await Promise.all([
      checkRegisteredAgent(client, body.buyerAgentId),
      checkRegisteredAgent(client, body.sellerAgentId),
    ]);
    const refusedGate = [buyerGate, sellerGate].find((gate) => !gate.registered);
    if (refusedGate) {
      const entry = await audit.append(
        -1,
        'counterparty-refused',
        `Refused escrow hire before payment: agent ${refusedGate.agentId} failed the CIS-8004 ` +
          `registry gate (${refusedGate.reason}). buyerAgentId=${body.buyerAgentId} ` +
          `sellerAgentId=${body.sellerAgentId}; no payment demanded, no escrow job created.`,
      );
      return sendJson(res, 403, {
        error: 'COUNTERPARTY_UNVERIFIED',
        reason: refusedGate.reason,
        agentId: refusedGate.agentId,
        auditHash: entry.hash,
        auditSeq: entry.seq,
      });
    }

    // -- x402 payment (upfront: settlement finalizes before the handler). --
    const url = new URL(req.url ?? '/', `http://127.0.0.1:${port}`);
    const context: HTTPRequestContext = {
      adapter: new NodeHttpAdapter(req, body, url),
      path: url.pathname,
      method: 'POST',
      paymentHeader: req.headers['payment-signature'] as string | undefined,
    };
    const processed = await httpServer.processHTTPRequest(context);
    if (processed.type === 'payment-error') {
      return writeInstructions(res, processed.response);
    }
    if (processed.type !== 'payment-verified') {
      return sendJson(res, 500, { error: 'UNEXPECTED_PAYMENT_STATE' });
    }
    const settlement = processed.beforeHandlerSettlement?.result;
    if (!settlement?.success || !settlement.transaction) {
      return sendJson(res, 402, {
        error: 'SETTLEMENT_NOT_COMPLETED',
        detail: settlement ?? null,
      });
    }

    // One settled payment creates exactly one job, even on client retry.
    const paymentKey = createHash('sha256')
      .update(JSON.stringify(processed.paymentPayload))
      .digest('hex');
    const existing = settledJobs.get(paymentKey);
    if (existing) {
      return sendJson(res, 200, { ...existing, deduplicated: true });
    }

    // -- Create + fund the escrow job (§10.1–§10.2). --
    const created = await createJob(client, signers.buyer, {
      seller: body.seller,
      arbiter: signers.owner.address,
      amount: body.amount,
      buyerAgentId: body.buyerAgentId,
      sellerAgentId: body.sellerAgentId,
      payWindowSecs: body.payWindowSecs,
      deliverWindowSecs: body.deliverWindowSecs,
      reviewWindowSecs: body.reviewWindowSecs,
    });
    const funded = await fundJob(client, signers.buyer, created.jobId, body.amount);
    const job = await viewJob(client, created.jobId);

    // -- Audit: record the decision and anchor its hash on-chain (§10.4). --
    const entry = await audit.append(
      created.jobId,
      'job-created',
      `Escrow job ${created.jobId} created and funded via the x402 hire flow. ` +
        `x402 settlement tx ${settlement.transaction} (fee ${SERVICE_FEE_MICRO_CCD} microCCD, payer ${settlement.payer ?? 'unknown'}); ` +
        `create tx ${created.txHash}; fund tx ${funded.txHash}; amount ${body.amount} SSDT; ` +
        `buyer agent ${body.buyerAgentId}, seller agent ${body.sellerAgentId} (registry gate passed).`,
    );
    const anchor = await anchorAudit(client, signers.owner, created.jobId, entry.hash);

    const responseBody: Record<string, unknown> = {
      jobId: created.jobId,
      transactionHash: created.txHash,
      auditHash: entry.hash,
      fundTxHash: funded.txHash,
      settlementTxHash: settlement.transaction,
      auditAnchorTxHash: anchor.txHash,
      status: enumVariant(job['status']),
    };
    settledJobs.set(paymentKey, responseBody);

    // Settlement receipt header (best-effort; the body carries the hashes).
    let headers: Record<string, string> = {
      'PAYMENT-RESPONSE': encodePaymentResponseHeader(settlement),
    };
    try {
      const settleResult = await httpServer.processSettlement(
        processed.paymentPayload,
        processed.paymentRequirements,
        processed.declaredExtensions,
        { request: context },
        undefined,
        processed.beforeHandlerSettlement,
      );
      if (settleResult.success) headers = { ...headers, ...settleResult.headers };
    } catch {
      // The upfront settlement is already finalized on-chain; a header
      // orchestration failure must not fail the completed hire.
    }
    return sendJson(res, 200, responseBody, headers);
  }

  const server = createServer((req, res) => {
    void (async () => {
      try {
        const url = new URL(req.url ?? '/', `http://127.0.0.1:${port}`);
        if (req.method === 'POST' && url.pathname === '/escrow/jobs') {
          await handleCreateJob(req, res);
          return;
        }
        const jobMatch = url.pathname.match(/^\/escrow\/jobs\/(\d+)$/);
        if (req.method === 'GET' && jobMatch) {
          const job = await viewJob(client, Number(jobMatch[1]));
          return sendJson(res, 200, { jobId: Number(jobMatch[1]), job });
        }
        if (req.method === 'GET' && url.pathname === '/health') {
          return sendJson(res, 200, {
            ok: true,
            network: CONCORDIUM_TESTNET_CAIP2,
            escrowIndex: Number(ESCROW_INDEX),
            tokenIndex: Number(TOKEN_INDEX),
            operator: signers.owner.address,
            serviceFeeMicroCcd: SERVICE_FEE_MICRO_CCD,
          });
        }
        return sendJson(res, 404, { error: 'NOT_FOUND' });
      } catch (error) {
        return sendJson(res, 500, {
          error: 'INTERNAL',
          detail: error instanceof Error ? error.message : String(error),
        });
      }
    })();
  });

  await new Promise<void>((resolve) => server.listen(port, '127.0.0.1', resolve));
  return {
    port,
    close: () =>
      new Promise<void>((resolve, reject) =>
        server.close((err) => (err ? reject(err) : resolve())),
      ),
  };
}

// ---------------------------------------------------------------------------
// Entrypoint
// ---------------------------------------------------------------------------

const isMain = process.argv[1] !== undefined && import.meta.url === `file://${process.argv[1]}`;
if (isMain) {
  const port = Number(process.env.SENTINEL_PORT ?? SERVER_PORT);
  const { close } = await startSentinelServer(port);
  console.log(`SettleSafe Sentinel listening on http://127.0.0.1:${port}`);
  console.log(`  POST /escrow/jobs      x402-paid escrow hire (testnet, upfront flow)`);
  console.log(`  GET  /escrow/jobs/:id  on-chain job state`);
  console.log(`  GET  /health           liveness`);
  const shutdown = () => {
    void close().then(() => process.exit(0));
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}
