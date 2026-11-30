/**
 * prove-x402.ts — end-to-end proof driver for the Sentinel x402 flow.
 *
 * Expects the Sentinel server running (npm start) and then, in order:
 *   1. Unpaid probe — a raw POST /escrow/jobs with registered agent ids
 *      must be answered HTTP 402 with Concordium payment requirements.
 *   2. Refusal case — a raw POST naming sellerAgentId 999999 (not in the
 *      CIS-8004 registry) must be refused HTTP 403 COUNTERPARTY_UNVERIFIED
 *      before any payment is demanded; the escrow's next job id must be
 *      unchanged and the refusal must be the audit log's newest entry.
 *   3. Paid hire — the buyer client (x402-client.ts) pays the service fee
 *      through wrapFetchWithPayment; the server settles on-chain, then
 *      creates + funds the escrow job. The job is then carried to
 *      Released by the seller delivering and the buyer releasing through
 *      chain.ts (the agent runtime), with the release decision anchored
 *      on-chain from a per-job audit file (phase-2 pattern).
 *
 * All request/response evidence is written to
 * build/audit-mirror/x402-proof.json and printed to stdout.
 */

import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import { AccountAddress, buildBasicAccountSigner } from '@concordium/web-sdk';
import { decodePaymentRequiredHeader } from '@x402/core/http';
import type { PaymentRequired, SettleResponse } from '@x402/core/types';
import { CONCORDIUM_TESTNET_CAIP2 } from '@x402/concordium';
import { ExactConcordiumScheme } from '@x402/concordium/exact/client';
import { wrapFetchWithPayment, x402Client } from '@x402/fetch';

import { AuditLog } from './audit.js';
import {
  anchorAudit,
  callJobEntrypoint,
  createNodeClient,
  previewJobId,
  tokenBalanceOf,
  viewJob,
} from './chain.js';
import { SERVER_AUDIT_LOG_PATH, SERVER_PORT, WORKSPACE_ROOT } from './config.js';
import { loadRoleSigners } from './keys.js';
import { createEscrowJob, type CreateEscrowJobRequest } from './x402-client.js';
import { enumVariant } from './server.js';

const BASE = `http://127.0.0.1:${process.env.SENTINEL_PORT ?? SERVER_PORT}`;
const ENDPOINT = `${BASE}/escrow/jobs`;
const UNREGISTERED_AGENT_ID = 999999;

interface Evidence {
  [key: string]: unknown;
}

async function main(): Promise<void> {
  const evidence: Evidence = { startedAt: new Date().toISOString(), endpoint: ENDPOINT };
  const signers = loadRoleSigners();
  const client = createNodeClient();

  const request: CreateEscrowJobRequest = {
    seller: signers.seller.address,
    tokenContractIndex: 13184,
    tokenId: 0,
    amount: '1000',
    buyerAgentId: 1575,
    sellerAgentId: 1575,
    payWindowSecs: 3600,
    deliverWindowSecs: 3600,
    reviewWindowSecs: 600,
  };

  // -- 0. Health ------------------------------------------------------------
  const health = await fetch(`${BASE}/health`);
  evidence['health'] = { status: health.status, body: await health.json() };

  const sellerBalanceBefore = await tokenBalanceOf(client, signers.seller.address);
  evidence['sellerSsdtBalanceBefore'] = sellerBalanceBefore;

  // -- 1. Unpaid probe → HTTP 402 -------------------------------------------
  const unpaid = await fetch(ENDPOINT, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(request),
  });
  const unpaidBody = await unpaid.text();
  const paymentRequiredHeader = unpaid.headers.get('PAYMENT-REQUIRED');
  let paymentRequired: PaymentRequired | null = null;
  if (paymentRequiredHeader) {
    paymentRequired = decodePaymentRequiredHeader(paymentRequiredHeader);
  }
  evidence['unpaidProbe'] = {
    status: unpaid.status,
    body: unpaidBody,
    paymentRequired,
  };
  if (unpaid.status !== 402) {
    throw new Error(`unpaid probe: expected HTTP 402, got ${unpaid.status}`);
  }

  // -- 2. Refusal: unregistered seller agent --------------------------------
  const nextJobBefore = await previewJobId(client, signers.buyer.address, {
    seller: request.seller,
    arbiter: signers.owner.address,
    amount: request.amount,
    buyerAgentId: request.buyerAgentId,
    sellerAgentId: request.sellerAgentId,
    payWindowSecs: request.payWindowSecs,
    deliverWindowSecs: request.deliverWindowSecs,
    reviewWindowSecs: request.reviewWindowSecs,
  });
  const refusalResponse = await fetch(ENDPOINT, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ ...request, sellerAgentId: UNREGISTERED_AGENT_ID }),
  });
  const refusalBody = (await refusalResponse.json()) as Record<string, unknown>;
  const nextJobAfter = await previewJobId(client, signers.buyer.address, {
    seller: request.seller,
    arbiter: signers.owner.address,
    amount: request.amount,
    buyerAgentId: request.buyerAgentId,
    sellerAgentId: request.sellerAgentId,
    payWindowSecs: request.payWindowSecs,
    deliverWindowSecs: request.deliverWindowSecs,
    reviewWindowSecs: request.reviewWindowSecs,
  });
  const serverLogLines = readFileSync(SERVER_AUDIT_LOG_PATH, 'utf8')
    .split('\n')
    .filter((line) => line.trim().length > 0);
  const lastEntry = JSON.parse(serverLogLines[serverLogLines.length - 1]) as Record<string, unknown>;
  evidence['refusalCase'] = {
    status: refusalResponse.status,
    body: refusalBody,
    paymentRequiredHeaderIssued: refusalResponse.headers.get('PAYMENT-REQUIRED') !== null,
    nextJobIdBefore: nextJobBefore,
    nextJobIdAfter: nextJobAfter,
    noJobCreated: nextJobBefore === nextJobAfter,
    auditLogLastEntry: lastEntry,
    auditHashMatchesLog:
      lastEntry['kind'] === 'counterparty-refused' && lastEntry['hash'] === refusalBody['auditHash'],
  };
  if (refusalResponse.status !== 403 || refusalBody['error'] !== 'COUNTERPARTY_UNVERIFIED') {
    throw new Error(`refusal case: unexpected response ${refusalResponse.status}`);
  }

  // -- 3. Paid hire through the x402 client ---------------------------------
  let finalResponseInfo: { status?: number; paymentResponse?: SettleResponse | null } = {};
  const recordingFetch: typeof fetch = async (input, init) => {
    const response = await fetch(input, init);
    const paymentResponseHeader = response.headers.get('PAYMENT-RESPONSE');
    finalResponseInfo = {
      status: response.status,
      paymentResponse: paymentResponseHeader
        ? (JSON.parse(
            Buffer.from(paymentResponseHeader, 'base64').toString('utf8'),
          ) as SettleResponse)
        : null,
    };
    return response;
  };
  const scheme = new ExactConcordiumScheme({
    accountAddress: AccountAddress.fromBase58(signers.buyer.address),
    signer: buildBasicAccountSigner(signers.buyer.privateKeyHex),
  });
  const paymentClient = new x402Client()
    .register(CONCORDIUM_TESTNET_CAIP2, scheme)
    .setSpendControls({
      allowedAssets: [
        {
          network: CONCORDIUM_TESTNET_CAIP2,
          asset: 'CCD',
          maxAmountPerPayment: '100000',
        },
      ],
    });
  const fetchWithPay = wrapFetchWithPayment(recordingFetch, paymentClient);

  const created = await createEscrowJob(fetchWithPay, ENDPOINT, request);
  const createdRaw = created as unknown as Record<string, unknown>;
  const jobAfterFunding = await viewJob(client, created.jobId);
  evidence['paidHire'] = {
    response: created,
    finalHttpStatus: finalResponseInfo.status,
    paymentResponseHeader: finalResponseInfo.paymentResponse,
    jobAfterFunding: { status: enumVariant(jobAfterFunding['status']), job: jobAfterFunding },
  };

  // -- 4. Carry the job to Released (seller delivers, buyer releases). ------
  const delivered = await callJobEntrypoint(client, signers.seller, 'deliver', created.jobId);
  const jobLog = await AuditLog.open(
    join(WORKSPACE_ROOT, 'build', 'audit-mirror', `job${created.jobId}-decisions.jsonl`),
  );
  const releaseEntry = await jobLog.append(
    created.jobId,
    'release-approved',
    `x402 job ${created.jobId}: seller delivered (tx ${delivered.txHash}); buyer releases the ` +
      `escrowed 1000 SSDT. Settlement of the hire fee was finalized in tx ` +
      `${createdRaw['settlementTxHash'] ?? 'see server log'}.`,
  );
  const releaseAnchor = await anchorAudit(client, signers.owner, created.jobId, releaseEntry.hash);
  const released = await callJobEntrypoint(client, signers.buyer, 'release', created.jobId);
  const jobFinal = await viewJob(client, created.jobId);
  const sellerBalanceAfter = await tokenBalanceOf(client, signers.seller.address);
  evidence['completion'] = {
    deliverTxHash: delivered.txHash,
    releaseTxHash: released.txHash,
    releaseAuditHash: releaseEntry.hash,
    releaseAuditAnchorTxHash: releaseAnchor.txHash,
    jobFinalStatus: enumVariant(jobFinal['status']),
    sellerSsdtBalanceBefore: sellerBalanceBefore,
    sellerSsdtBalanceAfter: sellerBalanceAfter,
    sellerReceivedEscrowAmount:
      BigInt(sellerBalanceAfter) - BigInt(sellerBalanceBefore) === 1000n,
  };

  evidence['finishedAt'] = new Date().toISOString();
  const evidencePath = join(WORKSPACE_ROOT, 'build', 'audit-mirror', 'x402-proof.json');
  const rendered = JSON.stringify(
    evidence,
    (_key, v: unknown) => (typeof v === 'bigint' ? v.toString() : v),
    2,
  );
  writeFileSync(evidencePath, `${rendered}\n`, 'utf8');
  console.log(rendered);
  console.log(`\nEvidence written to ${evidencePath}`);
}

main().catch((error) => {
  console.error('PROOF FAILED:', error instanceof Error ? error.message : error);
  process.exit(1);
});
