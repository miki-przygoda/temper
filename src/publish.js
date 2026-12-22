// ---- publish.js body: stage 5 ----
// Docs, then the owner's evidence, then the full gate. This script never pushes (A5):
// it returns `ready` with a PR title and body file, and the head pushes and opens the PR.

const publishErrors = validatePublishArgs(args);
if (publishErrors.length > 0) return { status: 'invalid', errors: publishErrors };

const publishDone = args.done;

// spec 3.1: {docs?, evidence?}, the sha each agent reported, never an empty one; on every result from here.
// Only a hex sha goes in (spec 8); any other reported value blocks its id.
const commits = {};
const blockedAt = (id, reason, cause) => ({ status: 'blocked', blocked: [blockedEntry(id, reason, cause)], commits });

// The blocked result for a non-null docs or evidence result r, or null to go on (phaseIssueOf).
const phaseIssue = (id, r) => phaseIssueOf(commits, id, r, (reason) => blockedAt(id, reason));

function firstLine(text) {
  return typeof text === 'string' ? text.split('\n')[0].trim() : '';
}

// POSIX single-quoted form, each ' written as '\'': the agent's summary is data, and sh
// must never expand backticks or $(...) in it (SECOND-SAFETY-1).
function shellQuote(text) {
  return `'${text.replace(/'/g, `'\\''`)}'`;
}

phase('Docs');
let docs = null;
if (!publishDone.includes('docs')) {
  docs = await agent(docsPrompt(args), { schema: DOCS_SCHEMA, label: 'docs', phase: 'Docs' });
  if (docs === null || docs === undefined) return blockedAt('docs', NOTHING, 'nothing');
  const docsIssue = phaseIssue('docs', docs);
  if (docsIssue) return docsIssue;
}

let evidence = null;
if (!publishDone.includes('evidence')) {
  evidence = await agent(evidencePrompt(args), { schema: EVIDENCE_SCHEMA, label: 'evidence', phase: 'Docs' });
  if (evidence === null || evidence === undefined) return blockedAt('evidence', NOTHING, 'nothing');
  const evidenceIssue = phaseIssue('evidence', evidence);
  if (evidenceIssue) return evidenceIssue;
}

phase('Gate');
const gate = await agent(gatePrompt(args), { schema: GATE_SCHEMA, label: 'gate', phase: 'Gate' });
// A gate agent that returned blocked (its throwaway worktree could not be used, for one) never ran
// the gate: blocked with its reason, so the resume reruns it (test-strength-and-docs-01).
const gateBlocked = gate ? phaseBlockedReason(gate) : null;
if (gateBlocked !== null) return blockedAt('gate', gateBlocked);
// Green means passed and a real exit status of 0; anything else is not green (spec 8).
if (!gate || gate.passed !== true || gate.exit_status !== 0) return { status: 'gate_failed', gate, commits };

const summaryLine = firstLine(docs && docs.summary);
const prTitle = summaryLine ? `${args.epic}: ${summaryLine}` : args.epic;
return {
  status: 'ready',
  docs,
  evidence,
  gate,
  pr: {
    title: prTitle,
    title_shell: shellQuote(prTitle),
    body_file: `${epicDir(args)}/pr-body.md`,
  },
  commits,
};
