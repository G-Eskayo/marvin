// The decisions parser for callers that aren't JavaScript (bin/gh, through lib/decisions_check.py; rule I2, marvin#742):
// a body on stdin, {present, problems, heading, asBuilt, questions} on stdout (asBuilt: lib/owner_decisions.py, marvin#231). A thin wrapper, so there is one parser.
import { parseDecisions, askingHeading, answersAsBuilt, detectOptionCaptions } from './decisions.js'

const MD_IMAGE = /!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+["']([^"']*)["'])?\s*\)/g

function extractImages(body) {
  const images = []
  const lines = String(body || '').split('\n')
  let inFence = false
  for (const line of lines) {
    if (/^\s*(```|~~~)/.test(line)) { inFence = !inFence; continue }
    if (inFence) continue
    for (const m of line.matchAll(MD_IMAGE)) {
      images.push({ caption: m[1].trim() })
    }
  }
  return images
}

let body = ''
process.stdin.setEncoding('utf8')
process.stdin.on('data', (chunk) => { body += chunk })
process.stdin.on('end', () => {
  const { present, problems, questions } = parseDecisions(body)
  // questions (marvin#1226): each id, its question and the options ticked, so lib/supersession.py reads earlier answers
  const qs = questions.map((q) => ({ id: q.id, question: q.question, chosen: q.options.filter((o) => o.checked).map((o) => o.label), answer: q.answer || null }))

  const images = extractImages(body)
  const optionPick = detectOptionCaptions(images)

  process.stdout.write(JSON.stringify({ present, problems, heading: askingHeading(body), asBuilt: answersAsBuilt(body), questions: qs, optionsWithoutDecisions: optionPick }) + '\n')
})
