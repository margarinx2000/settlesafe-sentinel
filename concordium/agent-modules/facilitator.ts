/**
 * facilitator.ts — an in-process x402 FacilitatorClient for Concordium.
 *
 * The Sentinel runs its own facilitator: the `@x402/concordium` exact
 * facilitator scheme, driven directly instead of over HTTP. The resource
 * server only ever sees the `FacilitatorClient` interface, so verify and
 * settle execute the genuine scheme logic — the facilitator sponsor
 * (the Sentinel operator account) co-signs the buyer's V1 sponsored
 * transaction, submits it, and waits for finalization.
 */

import type { FacilitatorClient } from '@x402/core/http';
import type {
  Network,
  PaymentPayload,
  PaymentRequirements,
  SettleResponse,
  SupportedResponse,
  VerifyResponse,
} from '@x402/core/types';
import { ExactConcordiumScheme } from '@x402/concordium/exact/facilitator';

/** FacilitatorClient backed by a local Concordium exact-scheme instance. */
export class LocalFacilitatorClient implements FacilitatorClient {
  constructor(
    private readonly scheme: ExactConcordiumScheme,
    private readonly network: Network,
  ) {}

  async verify(
    paymentPayload: PaymentPayload,
    paymentRequirements: PaymentRequirements,
  ): Promise<VerifyResponse> {
    return this.scheme.verify(paymentPayload, paymentRequirements);
  }

  async settle(
    paymentPayload: PaymentPayload,
    paymentRequirements: PaymentRequirements,
  ): Promise<SettleResponse> {
    return this.scheme.settle(paymentPayload, paymentRequirements);
  }

  async getSupported(): Promise<SupportedResponse> {
    return {
      kinds: [
        {
          x402Version: 2,
          scheme: 'exact',
          network: this.network,
          extra: this.scheme.getExtra(this.network),
        },
      ],
      extensions: [],
      signers: { [this.scheme.caipFamily]: this.scheme.getSigners(this.network) },
    };
  }
}
