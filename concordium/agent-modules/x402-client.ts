/**
 * x402-client.ts — paid escrow endpoint flow for SettleSafe Sentinel.
 *
 * The Sentinel charges for its escrow service over x402 (scheme `exact` on
 * Concordium testnet). A buyer agent calls the escrow API; the server
 * answers HTTP 402 with payment requirements; `wrapFetchWithPayment`
 * transparently builds, signs and attaches the Concordium payment, and
 * retries the request.
 *
 * Signer pattern (per the @x402/concordium 2.32.0 docs):
 *   ClientConcordiumSigner = { accountAddress, signer: buildBasicAccountSigner(key) }
 *
 * SDKs: @concordium/web-sdk 12.1.0, @x402/concordium 2.32.0, @x402/fetch 2.32.0.
 */

import { AccountAddress, buildBasicAccountSigner } from '@concordium/web-sdk';
import {
  CONCORDIUM_TESTNET_CAIP2,
  type ClientConcordiumSigner,
} from '@x402/concordium';
import { ExactConcordiumScheme } from '@x402/concordium/exact/client';
import { wrapFetchWithPayment, x402Client } from '@x402/fetch';

/** A fetch implementation that settles x402 payment challenges automatically. */
export type FetchWithPayment = ReturnType<typeof wrapFetchWithPayment>;

export interface EscrowClientConfig {
  /** Buyer's Concordium account address (base58check). */
  accountAddress: string;
  /**
   * Buyer's account private key (hex). Supplied by the caller from secure
   * storage at runtime — never hard-code, log, or commit a key.
   */
  privateKeyHex: string;
  /** Optional gRPC endpoint override for the payment scheme. */
  grpcUrl?: string;
  /** Whether to use TLS for the scheme's gRPC connection (default true). */
  useTls?: boolean;
}

/**
 * Build a payment-capable fetch for the Concordium testnet `exact` scheme.
 * The underlying x402 client is registered for the testnet CAIP-2 network
 * id (`ccd:4221332d34e1694168c2a0c0b3fd0f27`).
 */
export function createEscrowPaymentFetch(config: EscrowClientConfig): FetchWithPayment {
  const signer: ClientConcordiumSigner = {
    accountAddress: AccountAddress.fromBase58(config.accountAddress),
    signer: buildBasicAccountSigner(config.privateKeyHex),
  };
  const scheme = new ExactConcordiumScheme(signer, {
    grpcUrl: config.grpcUrl,
    useTls: config.useTls,
  });
  // The x402 client's default spend controls only auto-approve assets in
  // its built-in default table, which does not include native CCD — allow
  // it explicitly, capped at 1 CCD per payment (service fees are small;
  // the escrow principal moves separately as a token transfer).
  const client = new x402Client()
    .register(CONCORDIUM_TESTNET_CAIP2, scheme)
    .setSpendControls({
      allowedAssets: [
        {
          network: CONCORDIUM_TESTNET_CAIP2,
          asset: 'CCD',
          maxAmountPerPayment: '1000000',
        },
      ],
    });
  return wrapFetchWithPayment(fetch, client);
}

/** Body of a `POST /x402/escrow` create-job request. */
export interface CreateEscrowJobRequest {
  /** Seller's Concordium account address (base58check). */
  seller: string;
  /** CIS-2 token contract index holding the escrowed payment token. */
  tokenContractIndex: number;
  /** Token id within the CIS-2 contract (u64). */
  tokenId: number;
  /** Escrowed amount in the token's smallest unit, as a decimal string. */
  amount: string;
  /** CIS-8004 agent id of the buyer. */
  buyerAgentId: number;
  /** CIS-8004 agent id of the seller. */
  sellerAgentId: number;
  /** Seconds the buyer has to fund the job after creation. */
  payWindowSecs: number;
  /** Seconds the seller has to deliver after funding. */
  deliverWindowSecs: number;
  /** Seconds the buyer has to dispute after delivery before auto-release. */
  reviewWindowSecs: number;
}

/** Response of a successful `POST /x402/escrow` create-job call. */
export interface CreateEscrowJobResponse {
  /** On-chain escrow job id assigned by the escrow contract. */
  jobId: number;
  /** Transaction hash of the contract call that created the job. */
  transactionHash: string;
  /** Hash of the audit-trail entry recording this decision. */
  auditHash: string;
}

/**
 * Call the Sentinel's x402-paid escrow endpoint. The first request is
 * answered with HTTP 402; the payment fetch signs a Concordium payment for
 * the service fee and retries automatically, so callers only see the final
 * response.
 */
export async function createEscrowJob(
  fetchWithPay: FetchWithPayment,
  endpoint: string,
  request: CreateEscrowJobRequest,
): Promise<CreateEscrowJobResponse> {
  const response = await fetchWithPay(endpoint, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(request),
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`escrow endpoint failed: HTTP ${response.status}: ${detail}`);
  }
  return (await response.json()) as CreateEscrowJobResponse;
}

/** Body of a `POST /x402/escrow/{jobId}/evidence` submission. */
export interface SubmitEvidenceRequest {
  /** SHA-256 (hex) of the deliverable or service attestation being claimed. */
  evidenceHash: string;
  /** Human-readable pointer to the evidence (URL or content id). */
  evidenceUri: string;
}

/**
 * Submit delivery evidence for a job through the same paid endpoint family.
 * The Sentinel verifies the evidence, records the decision in the audit
 * trail, and the escrow contract's deadlines govern release from there.
 */
export async function submitEvidence(
  fetchWithPay: FetchWithPayment,
  endpoint: string,
  jobId: number,
  request: SubmitEvidenceRequest,
): Promise<{ accepted: boolean; auditHash: string }> {
  const response = await fetchWithPay(`${endpoint}/${jobId}/evidence`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(request),
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`evidence submission failed: HTTP ${response.status}: ${detail}`);
  }
  return (await response.json()) as { accepted: boolean; auditHash: string };
}
