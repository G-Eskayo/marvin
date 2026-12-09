import { listOpenPrsAcrossRepos } from './mr_repos.js'

// marvin#1466: where a full Mac's open-PR lists and boards come from. Gil, 2026-12-01: "Workshop and Review are both
// empty. Or I guess the mini is not responsive?" The Mini was fine and had just written its feed; the laptop asked
// GitHub itself, the gh gate paused it, and the pages went blank.
//
// With a peer feed (the laptop: createRemoteFeedSource) a read is answered from the Mini's feed while it is fresh
// (FALLBACK_STALE_MS), so the laptop makes no PR or board list call of its own. The feed and memory (githubState) are
// compared by time and the newer wins: a `fresh` read after a merge, or a local write (patch), stays until the Mini's
// copy of that repo is newer, so a merged PR never comes back from an older feed. A repo the feed doesn't carry, a
// stale feed or the Mini unreachable: one direct gh read through githubState (memory, backoff and last-good value as
// before), and the status says it was read directly. Without a peer feed (the Mini itself) nothing changes.

const LIGHT = ['number', 'title', 'url']
const cut = (list, light) => (light && Array.isArray(list) ? list.map((p) => Object.fromEntries(LIGHT.map((f) => [f, p?.[f]]))) : list)

export function createGithubReads({ githubState, feed = null, ghList, now = Date.now, onBackgroundRefresh = () => {} } = {}) {
  const kindOf = (light) => (feed ? 'prs' : light ? 'prs-light' : 'prs')

  // The newer of memory and the feed's entry; the feed's value is taken into memory (with the Mini's time) when newer.
  function newest(kind, repo, feedValue, feedAt) {
    const held = githubState.held(kind, repo)
    if (held && feedAt != null && held.at >= feedAt) {
      githubState.clearFailure(kind, repo)
      return held.value
    }
    githubState.put(kind, repo, feedValue, feedAt ?? now())
    return feedValue
  }

  async function feedFresh() {
    await feed.load()
    return feed.status().state === 'fresh'
  }

  async function openPrs(repo, { light = false, fresh = false, background = false } = {}) {
    if (!feed) return githubState.get(kindOf(light), repo, () => ghList(light)(repo), { fresh, background, onBackground: background ? onBackgroundRefresh : undefined })
    // A full list answers a light one, so the feed path keeps one kind in memory.
    const direct = () => githubState.get('prs', repo, () => ghList(false)(repo), { fresh, background, onBackground: background ? onBackgroundRefresh : undefined })
    if (fresh || !(await feedFresh())) return cut(await direct(), light)
    let value
    try {
      value = feed.openPrs(repo)
    } catch {
      return cut(await direct(), light) // not in the feed yet: this repo alone goes direct
    }
    return cut(newest('prs', repo, value, feed.readAt(repo, 'prs')), light)
  }

  async function board(repo, boardFetch) {
    const direct = () => githubState.get('board', repo, () => boardFetch(repo))
    if (!feed || !(await feedFresh())) return direct()
    let value
    try {
      value = feed.board(repo)
    } catch {
      return direct()
    }
    return newest('board', repo, value, feed.readAt(repo, 'board'))
  }

  return {
    openPrs,
    board,
    // When this repo's list was read (the Mini's time when it came from the feed). Always a number or null.
    listedAt: (repo, light = false) => githubState.fetchedAt(kindOf(light), repo),
    failing: (light = false) => githubState.failing(kindOf(light)),
    // What the list is built from, for the banner: null without a peer feed.
    source() {
      if (!feed) return null
      const st = feed.status()
      return { ...st, via: st.state === 'fresh' ? 'feed' : 'direct' }
    },
    refresh: () => feed?.refresh()
  }
}

// One MR Review listing: { prs (each with a numeric listedAt), errors, status }. `status` is what mr:listStatus hands
// the screen: every failing repo is named (none silently vanish), and lastGoodAt is when the data shown was true --
// the Mini's time for a feed read, this Mac's for a direct one -- kept from `previous` while anything is failing.
export async function readOpenPrsList({ repos, reads, light = false, fresh = false, background = false, previous = null, now = Date.now }) {
  const listed = await listOpenPrsAcrossRepos(repos, (repo) => reads.openPrs(repo, { light, fresh, background }), { listedAt: (repo) => reads.listedAt(repo, light) })
  const source = reads.source()
  const stale = reads.failing(light).filter((f) => !listed.errors.some((e) => e.repo === f.repo))
  const errors = [...listed.errors.map((e) => ({ repo: e.repo, message: e.message })), ...stale]
  const goodAt = source?.via === 'feed' ? source.dataAt ?? now() : now()
  const status = { errors, projects: repos.length, lastGoodAt: errors.length ? previous?.lastGoodAt ?? null : goodAt, source }
  return { prs: listed.prs, errors: listed.errors, status }
}

// One look again `delayMs` after a change ping, however many pings arrive meanwhile: the Mini re-reads a changed repo
// a few seconds after this Mac hears of it, so the read the ping itself causes can still get the Mini's older copy.
// A one-shot per burst of triggers, never a timer of its own.
export function createFollowUp({ delayMs, run, setTimer = setTimeout }) {
  let timer = null
  return () => {
    if (timer) return
    timer = setTimer(() => {
      timer = null
      try {
        run()
      } catch {
        // a follow-up is best-effort
      }
    }, delayMs)
    timer?.unref?.()
  }
}
