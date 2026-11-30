/**
 * keys.ts — signing-key derivation for the Sentinel agent runtime.
 *
 * The three demo roles (owner/buyer/seller) are credentials 0/1/2 of the
 * project testnet identity (BUILD-LOG §5). Their Ed25519 signing keys are
 * derived at runtime from the identity seed phrase stored in
 * `keys/project-seed.txt` (mode 600). The seed and the derived keys live
 * only in process memory: this module never logs, returns-to-log, or
 * persists key material anywhere.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import {
  AccountAddress,
  buildBasicAccountSigner,
  ConcordiumHdWallet,
  type AccountSigner,
} from '@concordium/web-sdk';

import { ROLE_CRED_NUMBERS, WORKSPACE_ROOT, loadRoleAccounts } from './config.js';

/** IP identity of the project identity on testnet (BUILD-LOG §5). */
const IP_IDENTITY = 0;
/** Identity index within the HD wallet. */
const IDENTITY_INDEX = 0;
/** Network the identity was issued on. */
const NETWORK = 'Testnet' as const;

/** A role's address plus everything needed to sign for it. */
export interface RoleSigner {
  role: keyof typeof ROLE_CRED_NUMBERS;
  address: string;
  addressType: AccountAddress.Type;
  signer: AccountSigner;
  /** Raw Ed25519 private key (hex). In-memory only — never log this. */
  privateKeyHex: string;
}

function deriveRoleSigner(
  wallet: ConcordiumHdWallet,
  role: keyof typeof ROLE_CRED_NUMBERS,
  address: string,
): RoleSigner {
  const rawKey = wallet.getAccountSigningKey(IP_IDENTITY, IDENTITY_INDEX, ROLE_CRED_NUMBERS[role]);
  const privateKeyHex = Buffer.from(rawKey).toString('hex');
  return {
    role,
    address,
    addressType: AccountAddress.fromBase58(address),
    signer: buildBasicAccountSigner(privateKeyHex),
    privateKeyHex,
  };
}

/** All three role signers, derived from the project seed phrase. */
export interface RoleSigners {
  owner: RoleSigner;
  buyer: RoleSigner;
  seller: RoleSigner;
}

/**
 * Load the seed phrase from secure storage and derive the three role
 * signers. Throws if the seed file is unreadable.
 */
export function loadRoleSigners(): RoleSigners {
  const seedPhrase = readFileSync(join(WORKSPACE_ROOT, 'keys', 'project-seed.txt'), 'utf8').trim();
  const wallet = ConcordiumHdWallet.fromSeedPhrase(seedPhrase, NETWORK);
  const accounts = loadRoleAccounts();
  return {
    owner: deriveRoleSigner(wallet, 'owner', accounts.owner),
    buyer: deriveRoleSigner(wallet, 'buyer', accounts.buyer),
    seller: deriveRoleSigner(wallet, 'seller', accounts.seller),
  };
}
