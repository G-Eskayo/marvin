import { existsSync, readFileSync, realpathSync, statSync } from 'fs'
import path from 'path'
import { owner } from './instance.js'
import { sniffMime } from './pr_images.js'
import { listRepoDocTree, fetchFileContent, searchableText } from './docs.js'
import { listLocalTree, readLocalFile, localFileStates } from './docs_local.js'
import { UNSORTED_ID } from './deliverables.js'
import { extractOutline } from '../../src/lib/docs_text.js'

// Everything the Docs tab asks for, driven by the project catalog
// (lib/project_catalog.py) instead of "GitHub repos with a CONTEXT.md": every
// project gets a card; its docs come from a local clone when one exists, else
// GitHub. The master "Where things are" doc is a pseudo-project at the top.
export const MASTER_ID = '__master__'
const CARD = { path: 'PROJECT.md', label: 'Project card' }
const MASTER_FILE = { path: 'WHERE-THINGS-ARE.md', label: 'Where things are' }
const copyAge = (copy) => ({ savedAt: copy?.savedAt ?? null, checkedAt: copy?.checkedAt ?? null })

// `saved` (docs_saved.js, #565) holds the saved copy of GitHub-only projects: with it, tree and content never call
// GitHub, and revalidate (sent once when a project is opened) is the only request.
// `deliverables` (deliverables.js, #570) is the outbox match map: each project's tree also carries the outbox items
// matched to it, and "Unsorted deliverables" lists what no project claims. Everything it returns is local or saved.
export { UNSORTED_ID }
// `onStatesChanged(id)`: the uncommitted/unpushed badges (local `git status`, 75-100 ms) are read after the tree is
// drawn, from the last-known states; when they differ, this is called so the open view redraws them in place.
// `loadRemoteImage(url)` (pr_images.js's signed-in loader) fetches a GitHub-only project's images: a plain <img> on
// raw.githubusercontent.com 404s for a private repo.
export const MAX_DOC_IMAGE_BYTES = 15 * 1024 * 1024 // the same cap as PR and outbox images
export function createDocsService({ getCatalog, exec, readMaster, fallbackRepos = () => [], saved = null, deliverables = null, onStatesChanged = () => {}, midWork = () => false, loadRemoteImage = null }) {
  const lastStates = new Map() // dir -> { path: state }
  const statesInflight = new Map()
  function refreshStates(id, dir) {
    if (statesInflight.has(dir)) return statesInflight.get(dir)
    const p = localFileStates(dir)
      .then((states) => {
        const before = JSON.stringify(lastStates.get(dir) ?? null)
        lastStates.set(dir, states)
        if (before !== JSON.stringify(states)) onStatesChanged(id)
        return states
      })
      .catch(() => lastStates.get(dir) || {})
      .finally(() => statesInflight.delete(dir))
    statesInflight.set(dir, p)
    return p
  }
  // Resolves once every background git status that is running now has finished (for tests and a clean shutdown:
  // removing a folder while git still writes in its .git fails). O(open repos); never rejects.
  const idle = () => Promise.all([...statesInflight.values()]).then(() => undefined)
  const outbox = () => deliverables?.view() || { byProject: {}, unsorted: { whole: [], leftovers: [] }, count: 0 }
  const unsortedEntry = () => (deliverables ? [{ id: UNSORTED_ID, name: 'Unsorted deliverables', kind: 'unsorted', status: 'active', local: null, count: outbox().count }] : [])
  const catalog = () => getCatalog()
  const dirOf = (rec) => (rec?.localPaths || []).find((p) => existsSync(p)) || null

  function find(id) {
    const cat = catalog()
    if (cat) return cat.projects.find((p) => p.id === id) || null
    // No catalog yet: treat the id as a GitHub repo name from the old doc-first list.
    return fallbackRepos().some((r) => r.name === id)
      ? { id, name: id, kind: 'repo', repo: `${owner()}/${id}`, localPaths: [], docs: { context: true, readme: true, adrCount: 0 }, summary_md: `# ${id}\n` }
      : null
  }
  const ghName = (rec) => rec.repo.split('/')[1]

  async function repos() {
    const cat = catalog()
    const master = { id: MASTER_ID, name: 'Where things are', kind: 'master', status: 'active', local: null, missing: readMaster() == null }
    if (!cat) {
      return { generated_at: null, repos: [master, ...unsortedEntry(), ...fallbackRepos().map((r) => ({ id: r.name, name: r.name, kind: 'repo', status: 'active', local: null }))] }
    }
    return {
      generated_at: cat.generated_at,
      repos: [
        master,
        ...unsortedEntry(),
        ...cat.projects.map((p) => ({
          id: p.id,
          name: p.name,
          kind: p.kind,
          status: p.status,
          local: dirOf(p),
          tags: p.tags,
          repo: p.repo,
          board: p.board,
          coldLocation: false  // TODO: check storage catalog for cold drive location
        }))
      ]
    }
  }

  async function tree(id) {
    if (id === UNSORTED_ID) {
      const u = outbox().unsorted
      return { source: 'unsorted', dir: null, tree: [], deliverables: u.whole, leftovers: u.leftovers }
    }
    const t = await docTree(id)
    return id === MASTER_ID ? t : { ...t, deliverables: outbox().byProject[id] || [] }
  }

  async function docTree(id) {
    if (id === MASTER_ID) return { source: 'master', dir: null, tree: [MASTER_FILE] }
    const rec = find(id)
    if (!rec) throw new Error(`Unknown project: ${id}`)
    const dir = dirOf(rec)
    if (dir) {
      // Saved state first: the last-known badges now (none on the first open), the fresh ones in the background.
      const states = lastStates.get(dir) || {}
      refreshStates(id, dir)
      const annotate = (e) => ({ ...e, state: states[e.path] || null })
      const local = listLocalTree(dir).map((e) => (e.section ? { ...e, items: e.items.map(annotate) } : annotate(e)))
      return { source: 'local', dir, tree: [CARD, ...local] }
    }
    if (saved && rec.repo) {
      const copy = saved.peek(rec.repo)
      if (copy?.tree?.length) return { source: 'github', dir: null, tree: [CARD, ...copy.tree], copy: copyAge(copy) }
      // No copy yet: what the catalog knows, at once; revalidate fills the copy and the view updates in place.
      const known = [...(rec.docs.context ? [{ path: 'CONTEXT.md', label: 'CONTEXT.md' }] : []), ...(rec.docs.readme ? [{ path: 'README.md', label: 'README.md' }] : [])]
      return { source: known.length ? 'github' : 'card', dir: null, tree: [CARD, ...known], copy: { savedAt: null, checkedAt: null } }
    }
    if (rec.repo && rec.docs.context) {
      try {
        return { source: 'github', dir: null, tree: [CARD, ...(await listRepoDocTree(exec, ghName(rec)))] }
      } catch {
        // fall through to what the catalog already knows
      }
    }
    const known = rec.repo && rec.docs.readme ? [{ path: 'README.md', label: 'README.md' }] : []
    return { source: rec.repo && known.length ? 'github' : 'card', dir: null, tree: [CARD, ...known] }
  }

  async function content(id, filePath) {
    if (id === MASTER_ID) {
      const text = readMaster()
      if (text == null) throw new Error('The master doc has not been generated yet')
      return text
    }
    const rec = find(id)
    if (!rec) throw new Error(`Unknown project: ${id}`)
    if (filePath === CARD.path) return rec.summary_md
    const dir = dirOf(rec)
    if (dir) return readLocalFile(dir, filePath)
    if (!rec.repo) throw new Error(`${rec.name} has no readable copy of ${filePath}`)
    if (saved) return saved.content(rec.repo, filePath)
    return fetchFileContent(exec, ghName(rec), filePath)
  }

  // An image a doc embeds (#539), resolved the way GitHub does: against the doc's own folder, with a leading '/' meaning
  // the repo root. A path that isn't found beside the doc is tried from the repo root too, which is how older docs wrote
  // them. Read from the local clone (so uncommitted images show), else through `loadRemoteImage`. Never outside the repo.
  async function image(id, docPath, src) {
    const no = (reason) => ({ ok: false, reason })
    if (typeof src !== 'string' || !src.trim()) return no('no image path')
    if (/^([a-z][a-z0-9+.-]*:|\/\/)/i.test(src)) return no('not a repo image')
    let clean
    try {
      clean = decodeURIComponent(src.split(/[?#]/)[0])
    } catch {
      return no('bad image path')
    }
    const rec = id === MASTER_ID ? null : find(id)
    if (!rec) return no('unknown project')
    const inside = (p) => p !== '..' && !p.startsWith('../') && !path.posix.isAbsolute(p)
    const fromRoot = path.posix.normalize(clean.replace(/^\/+/, ''))
    const besideDoc = path.posix.normalize(path.posix.join(path.posix.dirname(String(docPath || '')), clean))
    const candidates = [...new Set(clean.startsWith('/') ? [fromRoot] : [besideDoc, fromRoot])].filter(inside)
    if (!candidates.length) return no('outside the repo')
    const dir = dirOf(rec)
    if (dir) {
      let why = null // the most telling reason: a file that exists but isn't usable beats "not found"
      for (const rel of candidates) {
        const r = readRepoImage(dir, rel)
        if (r.ok) return r
        if (!why || why.reason === 'not found') why = r
      }
      return why
    }
    if (!rec.repo || !loadRemoteImage) return no(`no copy of ${rec.name} on this Mac`)
    let last = no('not found')
    for (const rel of candidates) {
      last = await loadRemoteImage(`https://raw.githubusercontent.com/${rec.repo}/HEAD/${rel.split('/').map(encodeURIComponent).join('/')}`)
      if (last?.ok) return last
    }
    return last || no('not found')
  }

  // The first heading of each doc, for the project overview's summary cards. Reads local files or the saved copy only.
  async function headings(id, paths) {
    const out = {}
    for (const p of (Array.isArray(paths) ? paths : []).slice(0, 12)) {
      try {
        const text = await content(id, String(p))
        out[p] = extractOutline(p.endsWith('.ipynb') ? '' : text)[0]?.text || null
      } catch {
        out[p] = null
      }
    }
    return out
  }

  // Sent once when a GitHub-only project is opened: one conditional request (a 304 is free). On a change the saved
  // copy is refreshed and the new tree comes back, so the open view can update in place.
  async function revalidate(id) {
    const rec = id === MASTER_ID ? null : find(id)
    if (!saved || !rec?.repo || dirOf(rec) || !(rec.docs.context || rec.docs.readme)) return { status: 'not-github' }
    const r = await saved.revalidate(rec.repo)
    const copy = saved.peek(rec.repo)
    return { ...r, tree: copy?.tree?.length ? [CARD, ...copy.tree] : undefined, copy: copyAge(copy) }
  }

  // Docs read live from disk (so uncommitted edits are searchable), plus every card and the master.
  async function localDocs() {
    const cat = catalog()
    const reposWithLocal = new Set()
    const docs = []
    const master = readMaster()
    if (master != null) docs.push({ repo: MASTER_ID, path: MASTER_FILE.path, label: MASTER_FILE.label, content: master })
    for (const rec of cat?.projects || []) {
      docs.push({ repo: rec.id, path: CARD.path, label: CARD.label, content: rec.summary_md })
      const dir = dirOf(rec)
      if (!dir) continue
      reposWithLocal.add(rec.id)
      // #611: a clone with work in it is not fast-forwarded (clone_freshen.js), so search its saved GitHub copy, which
      // is current. With no saved copy yet, the local files are searched as before: nothing disappears.
      const copy = midWork(dir) && saved && rec.repo ? saved.peek(rec.repo) : null
      if (copy?.tree?.length && copy.files) {
        for (const f of copy.tree.flatMap((e) => (e.section ? e.items : [e]))) {
          const text = copy.files[f.path]
          if (typeof text === 'string') docs.push({ repo: rec.id, path: f.path, label: f.label, content: searchableText(f.path, text) })
        }
        continue
      }
      const states = await localFileStates(dir)
      for (const f of listLocalTree(dir).flatMap((e) => (e.section ? e.items : [e]))) {
        try {
          docs.push({ repo: rec.id, path: f.path, label: f.label, content: searchableText(f.path, readLocalFile(dir, f.path)), state: states[f.path] || null })
        } catch {
          // unreadable file: the rest still searches
        }
      }
    }
    // Deliverables (#570): one search covers docs and deliverables. Cached per outbox item in deliverables.js.
    if (deliverables) docs.push(...deliverables.searchDocs())
    return { repos: reposWithLocal, docs }
  }

  function githubIndexRepos() {
    const cat = catalog()
    if (!cat) return fallbackRepos().map((r) => ({ name: r.name, id: r.name }))
    return cat.projects.filter((p) => p.repo && !dirOf(p) && (p.docs.context || p.docs.readme)).map((p) => ({ name: ghName(p), id: p.id, repo: p.repo }))
  }

  // The projects whose local clone the freshener may fast-forward (#611): every catalog project with a GitHub repo.
  // clone_freshen.js decides which of them are clean, and skips ~/.agents, worktrees and clones open in Xcode.
  const freshenTargets = () => (catalog()?.projects || []).filter((p) => p.repo)

  const localDirs = () => (catalog()?.projects || []).map(dirOf).filter(Boolean)

  return { repos, tree, content, image, headings, revalidate, localDocs, githubIndexRepos, localDirs, freshenTargets, idle }
}

// One image file inside a local clone: the real path (symlinks resolved) must stay inside the clone, and the bytes must
// be an image under the size cap.
function readRepoImage(dir, rel) {
  const no = (reason) => ({ ok: false, reason })
  try {
    const root = realpathSync(dir)
    const full = realpathSync(path.join(root, rel))
    if (full !== root && !full.startsWith(root + path.sep)) return no('outside the repo')
    const { size } = statSync(full)
    if (size > MAX_DOC_IMAGE_BYTES) return no(`too large (${Math.round(size / 1048576)} MB)`)
    const buf = readFileSync(full)
    const mime = sniffMime(buf, rel)
    if (!mime || !mime.startsWith('image/')) return no('not an image')
    return { ok: true, mime, dataUrl: `data:${mime};base64,${buf.toString('base64')}` }
  } catch (err) {
    return no(err?.code === 'ENOENT' ? 'not found' : String(err?.message || err))
  }
}
