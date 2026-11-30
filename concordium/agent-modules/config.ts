/**
 * config.ts — static configuration for the SettleSafe Sentinel agent runtime.
 *
 * All contract indices and account addresses are the phase-2 testnet
 * deployment recorded in BUILD-LOG.md §5–§7. Account addresses are read
 * from `keys/accounts.json` (addresses only — that file carries no keys).
 */

import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

/** Directory containing this module, in both src and dist layouts. */
const HERE = dirname(fileURLToPath(import.meta.url));

/**
 * Workspace root (~/workspace/concordium): the nearest ancestor directory
 * holding `keys/accounts.json`. Resolving by ascent keeps the path correct
 * from the TypeScript sources, the compiled `dist/` output, and the repo
 * mirror alike.
 */
function findWorkspaceRoot(start: string): string {
  let dir = start;
  for (let i = 0; i < 8; i++) {
    if (existsSync(join(dir, 'keys', 'accounts.json'))) return dir;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  throw new Error(`could not locate the Concordium workspace root above ${start}`);
}

export const WORKSPACE_ROOT = findWorkspaceRoot(HERE);

/** CIS-8004 Agent Registry, testnet contract index (BUILD-LOG §6.2). */
export const REGISTRY_INDEX = 12802n;
/** Escrow contract `settlesafe_escrow` v2, testnet index (BUILD-LOG §7.2). */
export const ESCROW_INDEX = 13189n;
/** Escrow contract name (schema + receive names). */
export const ESCROW_CONTRACT_NAME = 'settlesafe_escrow';
/** Test CIS-2 token `settlesafe_token`, testnet index (BUILD-LOG §6.1). */
export const TOKEN_INDEX = 13184n;
/** Token contract name. */
export const TOKEN_CONTRACT_NAME = 'settlesafe_token';
/** The escrowed token id (u64 0) as schema-JSON hex. */
export const ESCROW_TOKEN_ID_HEX = '0000000000000000';
/** The Sentinel's own CIS-8004 agent (token) id (BUILD-LOG §6.2). */
export const SENTINEL_AGENT_ID = 1575;

/** Public testnet gRPC endpoint (native protocol; see CONNECTIVITY.md). */
export const GRPC_HOST = 'grpc.testnet.concordium.com';
export const GRPC_PORT = 20000;

/** Sentinel service fee charged over x402, in microCCD (0.1 CCD). */
export const SERVICE_FEE_MICRO_CCD = '100000';
/** x402 payment validity window offered to buyers, in seconds. */
export const PAYMENT_TIMEOUT_SECONDS = 300;

/** Default HTTP port for the Sentinel server. */
export const SERVER_PORT = 4021;

/** Role addresses from the project identity (keys/accounts.json). */
export interface RoleAccounts {
  owner: string;
  buyer: string;
  seller: string;
}

interface AccountRecord {
  role: string;
  credNumber: number;
  address: string;
}

/** Load the three role account addresses (no key material in this file). */
export function loadRoleAccounts(): RoleAccounts {
  const raw = readFileSync(join(WORKSPACE_ROOT, 'keys', 'accounts.json'), 'utf8');
  const records = JSON.parse(raw) as AccountRecord[];
  const byRole = new Map(records.map((r) => [r.role, r.address]));
  const owner = byRole.get('owner');
  const buyer = byRole.get('buyer');
  const seller = byRole.get('seller');
  if (!owner || !buyer || !seller) {
    throw new Error('keys/accounts.json is missing one of the owner/buyer/seller roles');
  }
  return { owner, buyer, seller };
}

/** Credential numbers of the three roles within the project identity. */
export const ROLE_CRED_NUMBERS = { owner: 0, buyer: 1, seller: 2 } as const;

/** Absolute path of the audit mirror used by the running server. */
export const SERVER_AUDIT_LOG_PATH = join(
  WORKSPACE_ROOT,
  'build',
  'audit-mirror',
  'server-decisions.jsonl',
);
