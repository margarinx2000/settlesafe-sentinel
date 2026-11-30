/**
 * audit.ts — hash-chained audit log for SettleSafe Sentinel.
 *
 * Every policy decision the agent makes (escrow created, evidence verified,
 * release approved, dispute held, ...) is appended to a JSONL log where each
 * entry commits to the previous entry's hash:
 *
 *   hash(entry) = SHA-256( prev_hash_bytes || canonical_json(entry) )
 *
 * The entry hashes are anchored on-chain through the escrow contract's
 * `audit` entrypoint, so the off-chain log is tamper-evident against the
 * chain: rewriting any entry breaks every later hash and no longer matches
 * the anchored values (readable via the contract's `auditTrail` view).
 *
 * Canonical JSON here means: object keys sorted lexicographically, no
 * whitespace — the same encoding for writer and verifier.
 */

import { createHash } from 'node:crypto';
import { appendFile, readFile } from 'node:fs/promises';

import {
  CcdAmount,
  ContractAddress,
  ContractName,
  Energy,
  EntrypointName,
  Parameter,
  ReceiveName,
} from '@concordium/web-sdk';

import type { PreparedContractUpdate } from './registry.js';

/** The genesis link: 32 zero bytes, hex-encoded. */
export const GENESIS_HASH = '0'.repeat(64);

/** One audit-trail entry (a single line of the JSONL log). */
export interface AuditEntry {
  /** Monotonic sequence number, starting at 0. */
  seq: number;
  /** ISO-8601 timestamp of the decision. */
  ts: string;
  /** Escrow job the decision concerns. */
  jobId: number;
  /** Decision kind, e.g. 'job-created', 'evidence-verified', 'release'. */
  kind: string;
  /** Short human-readable summary of the decision and its grounds. */
  summary: string;
  /** Hash of the previous entry (GENESIS_HASH for seq 0). */
  prevHash: string;
  /** This entry's hash — the value anchored on-chain. */
  hash: string;
}

/** The fields committed into an entry's hash. */
interface CommittedFields {
  seq: number;
  ts: string;
  jobId: number;
  kind: string;
  summary: string;
}

/** Deterministic JSON: keys sorted, no insignificant whitespace. */
export function canonicalJson(value: unknown): string {
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value) as string;
  }
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(',')}]`;
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record).sort();
  const parts = keys.map((k) => `${JSON.stringify(k)}:${canonicalJson(record[k])}`);
  return `{${parts.join(',')}}`;
}

function hexToBytes(hex: string): Uint8Array {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(hex.slice(2 * i, 2 * i + 2), 16);
  }
  return out;
}

/** Compute an entry's hash from its committed fields and previous hash. */
export function computeEntryHash(fields: CommittedFields, prevHash: string): string {
  const digest = createHash('sha256');
  digest.update(hexToBytes(prevHash));
  digest.update(canonicalJson(fields), 'utf8');
  return digest.digest('hex');
}

/**
 * Append-only, hash-chained audit log backed by a JSONL file. Entries are
 * loaded (and the chain verified) before appending, so a tampered log is
 * refused rather than extended.
 */
export class AuditLog {
  private entries: AuditEntry[] = [];

  private constructor(private readonly filePath: string) {}

  /** Open (or create) the log at `filePath`, verifying the existing chain. */
  static async open(filePath: string): Promise<AuditLog> {
    const log = new AuditLog(filePath);
    let raw: string;
    try {
      raw = await readFile(filePath, 'utf8');
    } catch {
      raw = '';
    }
    const lines = raw.split('\n').filter((line) => line.trim().length > 0);
    log.entries = lines.map((line) => JSON.parse(line) as AuditEntry);
    const check = log.verifyChain();
    if (!check.valid) {
      throw new Error(`audit log chain is broken at seq ${check.brokenAt}: refusing to append`);
    }
    return log;
  }

  /** Hash of the latest entry, or the genesis hash for an empty log. */
  get headHash(): string {
    return this.entries.length === 0
      ? GENESIS_HASH
      : this.entries[this.entries.length - 1].hash;
  }

  /** All entries in order. */
  get all(): readonly AuditEntry[] {
    return this.entries;
  }

  /**
   * Append a decision and persist it. Returns the entry (its `hash` is the
   * value to anchor on-chain via the escrow contract's `audit` entrypoint).
   */
  async append(jobId: number, kind: string, summary: string): Promise<AuditEntry> {
    const fields: CommittedFields = {
      seq: this.entries.length,
      ts: new Date().toISOString(),
      jobId,
      kind,
      summary,
    };
    const entry: AuditEntry = {
      ...fields,
      prevHash: this.headHash,
      hash: computeEntryHash(fields, this.headHash),
    };
    await appendFile(this.filePath, `${JSON.stringify(entry)}\n`, 'utf8');
    this.entries.push(entry);
    return entry;
  }

  /** Recompute the whole chain; reports the first broken entry, if any. */
  verifyChain(): { valid: boolean; brokenAt: number | null } {
    let prevHash = GENESIS_HASH;
    for (const entry of this.entries) {
      const fields: CommittedFields = {
        seq: entry.seq,
        ts: entry.ts,
        jobId: entry.jobId,
        kind: entry.kind,
        summary: entry.summary,
      };
      if (entry.prevHash !== prevHash || entry.hash !== computeEntryHash(fields, prevHash)) {
        return { valid: false, brokenAt: entry.seq };
      }
      prevHash = entry.hash;
    }
    return { valid: true, brokenAt: null };
  }
}

// ---------------------------------------------------------------------------
// On-chain anchoring via the escrow contract's `audit` entrypoint
// ---------------------------------------------------------------------------

/** Entrypoints of the settlesafe_escrow contract used by this module. */
export const ESCROW = {
  contractName: 'settlesafe_escrow',
  auditEntrypoint: 'audit',
  auditEnergy: 30_000n,
} as const;

function serialU64LE(value: bigint): Uint8Array {
  const out = new Uint8Array(8);
  new DataView(out.buffer).setBigUint64(0, value, true);
  return out;
}

/**
 * Prepare the contract update that anchors `entryHashHex` for `jobId`:
 * the `audit` entrypoint takes `(job_id: u64, decision_hash: [u8; 32])`
 * and appends the hash to the job's on-chain trail. Only the contract
 * operator (the agent) may anchor. The returned payload is unsigned —
 * signing/submission stays with the caller's transaction flow.
 */
export function buildAuditAnchorUpdate(
  escrowContractIndex: bigint,
  jobId: number,
  entryHashHex: string,
): PreparedContractUpdate {
  if (!/^[0-9a-fA-F]{64}$/.test(entryHashHex)) {
    throw new Error(`expected a 32-byte hex entry hash, got: ${entryHashHex}`);
  }
  const hashBytes = hexToBytes(entryHashHex.toLowerCase());
  const serialized = new Uint8Array(8 + 32);
  serialized.set(serialU64LE(BigInt(jobId)), 0);
  serialized.set(hashBytes, 8);
  const buffer = serialized.buffer.slice(
    serialized.byteOffset,
    serialized.byteOffset + serialized.byteLength,
  ) as ArrayBuffer;
  return {
    address: ContractAddress.create(escrowContractIndex, 0n),
    receiveName: ReceiveName.create(
      ContractName.fromString(ESCROW.contractName),
      EntrypointName.fromString(ESCROW.auditEntrypoint),
    ),
    message: Parameter.fromBuffer(buffer),
    amount: CcdAmount.fromMicroCcd(0n),
    maxContractExecutionEnergy: Energy.create(ESCROW.auditEnergy),
  };
}
