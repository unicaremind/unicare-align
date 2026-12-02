/**
 * Independent Node.js (zero-dependency) verifier for conformance/golden/vectors_v1.json.
 *
 * Proves byte-for-byte cross-language parity with the Python reference
 * implementation using only Node built-ins (node:crypto, node:fs, node:assert).
 *
 * Run: node conformance/golden/verify_golden.mjs
 */

import assert from "node:assert/strict";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const corpusPath = path.join(__dirname, "vectors_v1.json");
const corpus = JSON.parse(fs.readFileSync(corpusPath, "utf8"));

function canonicalJson(value) {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map(canonicalJson).join(",") + "]";
  }
  const keys = Object.keys(value).sort();
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(value[k])).join(",") + "}";
}

function escapeNonAscii(str) {
  return str.replace(/[\u007f-\uffff]/g, (ch) => "\\u" + ch.charCodeAt(0).toString(16).padStart(4, "0"));
}

function canonicalDigest(value) {
  const payload = escapeNonAscii(canonicalJson(value));
  return crypto.createHash("sha256").update(payload, "utf8").digest("hex");
}

// 1. Verify canonical_digest vectors
for (const c of corpus.canonical_digest) {
  const actual = canonicalDigest(c.input);
  assert.equal(actual, c.expected_sha256, `canonical_digest mismatch for ${JSON.stringify(c.input)}`);
}

// 2. Verify HMAC-SHA256 pseudonym & deterministic date-shift vectors
for (const c of corpus.deid) {
  const pseudo = crypto
    .createHmac("sha256", Buffer.from(c.secret, "utf8"))
    .update(`${c.tenant_id}|${c.namespace}|${c.subject_id}`, "utf8")
    .digest("hex")
    .slice(0, 32);
  assert.equal(pseudo, c.expected_pseudonym, `hmac_pseudonym mismatch for ${c.subject_id}`);

  const shiftDigest = crypto
    .createHmac("sha256", Buffer.from(c.secret, "utf8"))
    .update(`${c.tenant_id}|date_shift|${c.subject_id}`, "utf8")
    .digest();
  const raw = shiftDigest.readBigUInt64BE(0);
  const span = BigInt(2 * c.max_shift_days);
  const slot = Number(raw % span);
  const shiftDays = slot < c.max_shift_days ? slot - c.max_shift_days : slot - c.max_shift_days + 1;
  assert.equal(shiftDays, c.expected_shift_days, `date_shift mismatch for ${c.subject_id}`);
}

// 3. Verify patient_grouped_split SHA-256 deterministic bucket assignment
const splitCase = corpus.patient_grouped_split;
const cumulative = [];
let running = 0;
for (const [name, weight] of splitCase.ratios) {
  running += weight;
  cumulative.push([name, running]);
}
const actualSplits = Object.fromEntries(splitCase.ratios.map(([name]) => [name, []]));
for (const rec of splitCase.records) {
  const groupVal = String(rec[splitCase.group_field]).trim();
  const dig = crypto.createHash("sha256").update(`${splitCase.seed}|${groupVal}`, "utf8").digest();
  const unit = Number(dig.readBigUInt64BE(0)) / 2 ** 64;
  let bucket = cumulative[cumulative.length - 1][0];
  for (const [name, upper] of cumulative) {
    if (unit < upper) {
      bucket = name;
      break;
    }
  }
  actualSplits[bucket].push(rec.record_id);
}
assert.deepEqual(actualSplits, splitCase.expected_splits, "patient_grouped_split mismatch");

// 4. Verify drift PSI & JSD metrics
const EPS = 1e-6;
let psi = 0;
for (let i = 0; i < corpus.drift_metrics.psi.expected.length; i++) {
  const e = Math.max(corpus.drift_metrics.psi.expected[i], EPS);
  const a = Math.max(corpus.drift_metrics.psi.actual[i], EPS);
  psi += (a - e) * Math.log(a / e);
}
assert.ok(Math.abs(psi - corpus.drift_metrics.psi.expected_psi) < 1e-9, "PSI mismatch");

const keys = new Set([
  ...Object.keys(corpus.drift_metrics.jsd.expected),
  ...Object.keys(corpus.drift_metrics.jsd.actual),
]);
let jsd = 0;
for (const k of keys) {
  const p = corpus.drift_metrics.jsd.expected[k] ?? 0;
  const q = corpus.drift_metrics.jsd.actual[k] ?? 0;
  const m = 0.5 * (p + q);
  if (p > 0) jsd += 0.5 * p * Math.log2(p / m);
  if (q > 0) jsd += 0.5 * q * Math.log2(q / m);
}
assert.ok(Math.abs(jsd - corpus.drift_metrics.jsd.expected_jsd) < 1e-9, "JSD mismatch");

console.log("NODE_GOLDEN_CONFORMANCE_PASS", {
  corpus_version: corpus.corpus_version,
  verified: ["canonical_digest", "deid", "patient_grouped_split", "drift_metrics"],
});
