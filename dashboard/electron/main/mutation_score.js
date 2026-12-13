// Mirrors lib/auto_merge_shadow.py's _SCORE regex for parsing mutation test scores
const SCORE_REGEX = /mutation\s+score[^0-9\n]{0,20}(\d{1,3})\s*%|\*\*score:\*\*\s*(\d{1,3})\s*%/i

export function mutationScore(body) {
  const match = SCORE_REGEX.exec(body || '')
  if (!match) return null
  const n = parseInt(match[1] || match[2], 10)
  return n >= 0 && n <= 100 ? n : null
}
