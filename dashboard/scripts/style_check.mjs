#!/usr/bin/env node
// The dashboard's code style, judged only on the lines a branch adds (marvin#1679).
//
// Why lines, not files: measured 2026-12-10, a whole-file formatter (prettier, any width or comma setting) matched only
// 54 of 490 dashboard files, so requiring it on every touched file would rewrite whole files and cause the very
// conflicts this exists to stop. The rules in ../eslint.style.config.mjs are what the code already does (480 of 490
// files pass): single quotes, no semicolons, double quotes in JSX attributes.
//
//   node dashboard/scripts/style_check.mjs [--base <ref>] [--fix]   base defaults to $MARVIN_BASE, then origin/main
//
// The Rules check runs it (lib/rule_checks.py `style`, CI's required "Rules"); its tests are
// dashboard/test/code_style.test.js. The builder runs --fix on what it changed before committing (lib/mr_raiser.py).
import { execFileSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { ESLint } from 'eslint'
import styleConfig from '../eslint.style.config.mjs'

const EXT = /\.(js|jsx|mjs)$/
const NEVER = /^dashboard\/(src\/vendor|dist|out|node_modules|coverage)\//

// `git diff --name-status` lines -> the dashboard JS/JSX files that exist after the change (added, modified, renamed).
export function styleFiles(nameStatus) {
  const out = []
  for (const line of String(nameStatus || '').split('\n')) {
    const parts = line.split('\t')
    if (parts.length < 2) continue
    const status = parts[0]
    if (status.startsWith('D')) continue
    const path = parts[parts.length - 1]
    if (path.startsWith('dashboard/') && EXT.test(path) && !NEVER.test(path)) out.push(path)
  }
  return out
}

// A `git diff -U0` for one file -> the set of new-side line numbers it adds.
export function addedLines(diff) {
  const lines = new Set()
  for (const m of String(diff || '').matchAll(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/gm)) {
    const start = Number(m[1])
    const count = m[2] === undefined ? 1 : Number(m[2])
    for (let i = 0; i < count; i++) lines.add(start + i)
  }
  return lines
}

// ESLint messages -> only those on added lines ('all' for a new file). A parse error counts only on an added line.
export function keepAdded(messages, added) {
  return (messages || []).filter((m) => added === 'all' || added.has(m.line))
}

function git(repo, ...args) {
  return execFileSync('git', args, { cwd: repo, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
}

// Apply ESLint's own fixes for the kept problems only, last first, so an untouched legacy line is never rewritten.
export function applyFixes(text, messages) {
  const fixes = messages.map((m) => m.fix).filter(Boolean).sort((a, b) => b.range[0] - a.range[0])
  let out = text
  let floor = Infinity
  for (const f of fixes) {
    if (f.range[1] > floor) continue  // overlaps a fix already applied
    out = out.slice(0, f.range[0]) + f.text + out.slice(f.range[1])
    floor = f.range[0]
  }
  return out
}

// Judge the lines added since the merge base of `base` and HEAD, in the working tree: in CI that is the PR's commits;
// for the builder (fix: true, after `git add -A`) it includes what it is about to commit.
export async function checkStyle({ repo, base, fix = false }) {
  let from
  try {
    from = git(repo, 'merge-base', base, 'HEAD').trim()
  } catch {
    throw new Error(`style check: base ${base} is not a commit this checkout has (fetch it, or set MARVIN_BASE)`)
  }
  const nameStatus = git(repo, 'diff', '--name-status', '-M', from, '--', 'dashboard')
  const files = styleFiles(nameStatus)
  if (!files.length) return { files, problems: [] }
  const created = new Set(nameStatus.split('\n').filter((l) => l.startsWith('A\t')).map((l) => l.split('\t')[1]))
  const eslint = new ESLint({ cwd: repo, overrideConfigFile: true, overrideConfig: styleConfig,
    errorOnUnmatchedPattern: false, warnIgnored: false })
  const results = await eslint.lintFiles(files.map((f) => join(repo, f)))
  const problems = []
  for (const r of results) {
    const file = r.filePath.slice(repo.replace(/\/$/, '').length + 1)
    const added = created.has(file) ? 'all' : addedLines(git(repo, 'diff', '-U0', from, '--', file))
    let kept = keepAdded(r.messages, added)
    // Several passes, as ESLint's own --fix does: one rule's fix can overlap another's (semi keeps the string beside it).
    for (let pass = 0; fix && pass < 10 && kept.some((m) => m.fix); pass++) {
      writeFileSync(r.filePath, applyFixes(readFileSync(r.filePath, 'utf8'), kept))
      const [again] = await eslint.lintFiles([r.filePath])
      kept = keepAdded(again.messages, created.has(file) ? 'all' : addedLines(git(repo, 'diff', '-U0', from, '--', file)))
    }
    for (const m of kept) problems.push({ file, line: m.line, ruleId: m.ruleId, message: m.message })
  }
  return { files, problems }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2)
  const at = args.indexOf('--base')
  const base = at >= 0 ? args[at + 1] : process.env.MARVIN_BASE || 'origin/main'
  const repo = git(dirname(fileURLToPath(import.meta.url)), 'rev-parse', '--show-toplevel').trim()
  checkStyle({ repo, base, fix: args.includes('--fix') }).then(({ files, problems }) => {
    for (const p of problems) console.log(`${p.file}:${p.line} ${p.ruleId || 'parse'}: ${p.message}`)
    console.log(`style check: ${files.length} changed file(s), ${problems.length} problem(s) on added lines`)
    process.exit(problems.length ? 1 : 0)
  }, (err) => { console.error(err.message); process.exit(2) })
}
