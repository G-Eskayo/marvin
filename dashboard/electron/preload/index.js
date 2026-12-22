import { contextBridge, ipcRenderer } from 'electron'

// Expose a safe, read-only API to the renderer via window.api. Deliberately
// no write methods -- this dashboard is a viewer onto metrics_registry.py's
// data (G-Eskayo/marvin#2), which owns writing.
contextBridge.exposeInMainWorld('api', {
  metrics: {
    index: () => ipcRenderer.invoke('metrics:index'),
    subsystems: () => ipcRenderer.invoke('metrics:subsystems'),
    history: (subsystem) => ipcRenderer.invoke('metrics:history', subsystem),
    usage: () => ipcRenderer.invoke('metrics:usage'),
    githubTraffic: () => ipcRenderer.invoke('metrics:githubTraffic')
  },
  decisions: {
    submit: (payload) => ipcRenderer.invoke('decisions:submit', payload),
    // The record comment landing after a submit already shown (local-first). callback({repo, number, commentUrl, ...}).
    onRecorded: (callback) => {
      const listener = (_e, rec) => callback(rec)
      ipcRenderer.on('decisions:recorded', listener)
      return () => ipcRenderer.removeListener('decisions:recorded', listener)
    }
  },
  mr: {
    list: () => ipcRenderer.invoke('mr:list'),
    projects: () => ipcRenderer.invoke('mr:projects'),
    helperTabs: () => ipcRenderer.invoke('mr:helperTabs'),
    // Confirmation happens in the main process via a native dialog, not here --
    // see the comment on the mr:approve handler for why.
    approve: (pr) => ipcRenderer.invoke('mr:approve', pr),
    mergeState: (url, head) => ipcRenderer.invoke('mr:mergeState', url, head),
    // marvin#568: every change to a PR's merge (stage events, the end) pushed from the main process. Returns an
    // unsubscribe function. callback(url, op).
    onMergeEvent: (callback) => {
      const listener = (_e, url, op) => callback(url, op)
      ipcRenderer.on('mr:mergeEvent', listener)
      return () => ipcRenderer.removeListener('mr:mergeEvent', listener)
    },
    clearSentBack: (url) => ipcRenderer.invoke('mr:clearSentBack', url),
    sendBackForOptions: (payload) => ipcRenderer.invoke('mr:sendBackForOptions', payload),
    deny: (payload) => ipcRenderer.invoke('mr:deny', payload),
    ticketContext: (ticketRef, repo) => ipcRenderer.invoke('mr:ticketContext', ticketRef, repo),
    // A PR description image as a data: URL, fetched by the main process (private repos need the credential).
    image: (url, kind) => ipcRenderer.invoke('mr:image', url, kind),
    // A PR's mock-up in its own sandboxed MARVIN window (#938): { repo, number, sha, ref, path } -> { ok } | { ok: false, reason }.
    openMockup: (args) => ipcRenderer.invoke('mr:openMockup', args),
    parity: () => ipcRenderer.invoke('mr:parity'),
    reviewStatus: () => ipcRenderer.invoke('mr:reviewStatus'),
    autoMergeReport: () => ipcRenderer.invoke('mr:autoMergeReport'),
    // The Merged view (#419): saved history now, or a fresh read; and one PR's read-only detail.
    history: (opts) => ipcRenderer.invoke('mr:history', opts),
    listStatus: () => ipcRenderer.invoke('mr:listStatus'),
    historyDetail: (url) => ipcRenderer.invoke('mr:historyDetail', url),
    markSeen: (prNumbers) => ipcRenderer.invoke('mr:markSeen', prNumbers),
    // Fires whenever the webhook-server's /mr-ready ping reaches this
    // machine's own refresh_server.js. Returns an unsubscribe function.
    onRefresh: (callback) => {
      const listener = () => callback()
      ipcRenderer.on('mr:refresh', listener)
      return () => ipcRenderer.removeListener('mr:refresh', listener)
    },
    // GitHub disagreed with an action already shown, and the view now shows GitHub's version (local-first).
    // callback({repo, number, url, message}).
    onCorrected: (callback) => {
      const listener = (_e, c) => callback(c)
      ipcRenderer.on('mr:corrected', listener)
      return () => ipcRenderer.removeListener('mr:corrected', listener)
    }
  },
  dispatch: {
    status: () => ipcRenderer.invoke('dispatch:status')
  },
  devices: {
    status: () => ipcRenderer.invoke('devices:status')
  },
  dispatch: {
    getConcurrency: () => ipcRenderer.invoke('dispatch:getConcurrency'),
    setConcurrency: (settings) => ipcRenderer.invoke('dispatch:setConcurrency', settings),
    scanNow: () => ipcRenderer.invoke('dispatch:scanNow')
  },
  queue: {
    list: () => ipcRenderer.invoke('queue:list')
  },
  profiles: {
    list: () => ipcRenderer.invoke('profiles:list'),
    goals: () => ipcRenderer.invoke('profiles:goals'),
    setDispatch: (repo, value) => ipcRenderer.invoke('profiles:setDispatch', repo, value),
    selftest: (repo) => ipcRenderer.invoke('profiles:selftest', repo)
  },
  working: {
    now: () => ipcRenderer.invoke('working:now')
  },
  support: {
    // ADR 0073: the IT button (helped install) and the Support tab (helper install). state() reads the saved cache only.
    config: () => ipcRenderer.invoke('support:config'),
    state: () => ipcRenderer.invoke('support:state'),
    act: (cmd, request) => ipcRenderer.invoke('support:act', cmd, request),
    // A notice was clicked: { repo, number } of the request to open.
    onFocus: (callback) => {
      const listener = (_event, target) => callback(target)
      ipcRenderer.on('support:focus', listener)
      return () => ipcRenderer.removeListener('support:focus', listener)
    }
  },
  marvin: {
    // Opens a MARVIN session in WezTerm on this Mac: { ticket } for its worktree, or no ticket for home.
    openSession: (request) => ipcRenderer.invoke('marvin:openSession', request),
    // marvin#1064: { macs: [{ id, here, status: 'ok'|'wezterm-down'|'unreachable'|'error', chats: [...] }] }
    listChats: () => ipcRenderer.invoke('marvin:listChats'),
    // marvin#1067: { ok, why? }; refused unless the chat is idle and no prompt is on its screen
    sendToChat: (id, text) => ipcRenderer.invoke('marvin:sendToChat', { id, text })
  },
  proposals: {
    list: () => ipcRenderer.invoke('proposals:list'),
    act: (id, action, args) => ipcRenderer.invoke('proposals:act', id, action, args)
  },
  // Boot sequence (#431): { show, data } -- show is true once per app launch.
  boot: {
    data: () => ipcRenderer.invoke('boot:data')
  },
  safety: {
    reviews: () => ipcRenderer.invoke('safety:reviews'),
    answer: (id, kind, text) => ipcRenderer.invoke('safety:answer', id, kind, text)
  },
  health: {
    status: () => ipcRenderer.invoke('health:status'),
    agents: () => ipcRenderer.invoke('health:agents'),
    ticketAgents: () => ipcRenderer.invoke('health:ticketAgents'),
    refresh: () => ipcRenderer.invoke('health:refresh'),
    rebuildGraph: () => ipcRenderer.invoke('health:rebuildGraph'),
    readiness: () => ipcRenderer.invoke('health:readiness'),
    setMergeFromDashboard: (repo, value) => ipcRenderer.invoke('health:setMergeFromDashboard', repo, value),
    setDispatch: (repo, value) => ipcRenderer.invoke('health:setDispatch', repo, value)
  },
  storage: {
    status: () => ipcRenderer.invoke('storage:status'),
    restore: (itemId) => ipcRenderer.invoke('storage:restore', itemId),
    pin: (itemId, pinned) => ipcRenderer.invoke('storage:pin', itemId, pinned)
  },
  loops: {
    status: () => ipcRenderer.invoke('loops:status'),
    fix: (id) => ipcRenderer.invoke('loops:fix', id)
  },
  alerts: {
    status: () => ipcRenderer.invoke('alerts:status'),
    test: () => ipcRenderer.invoke('alerts:test')
  },
  disk: {
    categories: (device) => ipcRenderer.invoke('disk:categories', device),
    marvinTotals: (device) => ipcRenderer.invoke('disk:marvinTotals', device),
    marvinTrend: (device, days) => ipcRenderer.invoke('disk:marvinTrend', device, days),
    marvinFolders: (device, part) => ipcRenderer.invoke('disk:marvinFolders', device, part),
    marvinAttribution: (part, date, device) => ipcRenderer.invoke('disk:marvinAttribution', part, date, device)
  },
  accounts: {
    list: (opts) => ipcRenderer.invoke('accounts:list', opts),
    renew: (id, machine) => ipcRenderer.invoke('accounts:renew', id, machine)
  },
  instance: {
    features: () => ipcRenderer.invoke('instance:features'),
    setFeature: (name, value) => ipcRenderer.invoke('instance:setFeature', name, value)
  },
  docs: {
    repos: () => ipcRenderer.invoke('docs:repos'),
    refresh: () => ipcRenderer.invoke('docs:refresh'),
    build: () => ipcRenderer.invoke('docs:build'),
    tree: (repo) => ipcRenderer.invoke('docs:tree', repo),
    content: (repo, path) => ipcRenderer.invoke('docs:content', repo, path),
    image: (repo, docPath, src) => ipcRenderer.invoke('docs:image', repo, docPath, src),
    revalidate: (repo) => ipcRenderer.invoke('docs:revalidate', repo),
    freshen: () => ipcRenderer.invoke('docs:freshen'),
    headings: (repo, paths) => ipcRenderer.invoke('docs:headings', repo, paths),
    search: (query, opts) => ipcRenderer.invoke('docs:search', query, opts),
    files: (query) => ipcRenderer.invoke('docs:files', query),
    reveal: (filePath) => ipcRenderer.invoke('docs:reveal', filePath),
    openLink: (filePath) => ipcRenderer.invoke('docs:openLink', filePath)
  },
  outbox: {
    list: (relPath) => ipcRenderer.invoke('outbox:list', relPath),
    summary: (relPath) => ipcRenderer.invoke('outbox:summary', relPath),
    preview: (relPath) => ipcRenderer.invoke('outbox:preview', relPath),
    thumb: (relPath) => ipcRenderer.invoke('outbox:thumb', relPath),
    content: (relPath) => ipcRenderer.invoke('outbox:content', relPath),
    image: (fromRel, src) => ipcRenderer.invoke('outbox:image', fromRel, src),
    reveal: (relPath) => ipcRenderer.invoke('outbox:reveal', relPath),
    open: (relPath) => ipcRenderer.invoke('outbox:open', relPath),
    openLink: (url) => ipcRenderer.invoke('outbox:openLink', url)
  },
  // `marvin show` windows (#715): each window asks for its own item; the main window is told to open Docs at one.
  show: {
    current: () => ipcRenderer.invoke('show:current'),
    read: () => ipcRenderer.invoke('show:read'),
    select: (id) => ipcRenderer.invoke('show:select', id),
    image: (src) => ipcRenderer.invoke('show:image', src),
    openInDocs: () => ipcRenderer.invoke('show:openInDocs'),
    openLink: (url) => ipcRenderer.invoke('show:openLink', url),
    jumpBack: () => ipcRenderer.invoke('show:jumpBack'),
    // A shown web page is drawn by the main process in the area this page reserves for it.
    setWebBounds: (rect) => ipcRenderer.invoke('show:webBounds', rect),
    onWeb: (callback) => {
      const listener = (_e, state) => callback(state)
      ipcRenderer.on('show:web', listener)
      return () => ipcRenderer.removeListener('show:web', listener)
    },
    onItem: (callback) => {
      const listener = (_e, item) => callback(item)
      ipcRenderer.on('show:item', listener)
      return () => ipcRenderer.removeListener('show:item', listener)
    },
    onOpenInDocs: (callback) => {
      const listener = (_e, target) => callback(target)
      ipcRenderer.on('show:openInDocs', listener)
      return () => ipcRenderer.removeListener('show:openInDocs', listener)
    },
    onOpenTicket: (callback) => {
      const listener = (_e, target) => callback(target)
      ipcRenderer.on('show:openTicket', listener)
      return () => ipcRenderer.removeListener('show:openTicket', listener)
    },
    openInWorkshop: () => ipcRenderer.invoke('show:openInWorkshop'),
    onOpenInWorkshop: (callback) => {
      const listener = (_e, target) => callback(target)
      ipcRenderer.on('show:openInWorkshop', listener)
      return () => ipcRenderer.removeListener('show:openInWorkshop', listener)
    }
  },
  portfolio: {
    // Opens the dev site in Google Chrome, or takes you to the tab that already has it (marvin#377).
    openDevSite: () => ipcRenderer.invoke('portfolio:openDevSite'),
    components: () => ipcRenderer.invoke('portfolio:components'),
    saveComponent: (name, html, notes) => ipcRenderer.invoke('portfolio:component:save', name, html, notes),
    createComponent: (name, html, notes) => ipcRenderer.invoke('portfolio:component:create', name, html, notes),
    previewHead: () => ipcRenderer.invoke('portfolio:preview-head'),
    contentTemplates: () => ipcRenderer.invoke('portfolio:content:templates'),
    contentReport: () => ipcRenderer.invoke('portfolio:content:report'),
    rules: () => ipcRenderer.invoke('portfolio:rules'),
    saveRules: (overrides) => ipcRenderer.invoke('portfolio:rules:save', overrides),
    guide: () => ipcRenderer.invoke('portfolio:guide'),
    saveGuide: (text) => ipcRenderer.invoke('portfolio:guide:save', text),
    latestEval: () => ipcRenderer.invoke('portfolio:eval:latest'),
    runEval: () => ipcRenderer.invoke('portfolio:eval:run'),
    images: () => ipcRenderer.invoke('portfolio:images'),
    generateImage: (slug) => ipcRenderer.invoke('portfolio:image:generate', slug),
    imageMotifs: () => ipcRenderer.invoke('portfolio:image:motifs'),
    imageVariants: (slug) => ipcRenderer.invoke('portfolio:image:variants', slug),
    newImageVariant: (slug, motif) => ipcRenderer.invoke('portfolio:image:variant:new', slug, motif),
    chooseImageVariant: (slug, motif, salt) => ipcRenderer.invoke('portfolio:image:variant:choose', slug, motif, salt),
    addProject: (spec, opts) => ipcRenderer.invoke('portfolio:project:add', spec, opts),
    pipelineStatus: () => ipcRenderer.invoke('portfolio:pipeline:status'),
    runPipeline: () => ipcRenderer.invoke('portfolio:pipeline:run'),
    elements: () => ipcRenderer.invoke('portfolio:elements'),
    verifyElement: (id) => ipcRenderer.invoke('portfolio:element:verify', id),
    applyImages: () => ipcRenderer.invoke('portfolio:images:apply'),
    deleteImageVariant: (slug, motif, salt) => ipcRenderer.invoke('portfolio:image:variant:delete', slug, motif, salt),
    variantPreview: (slug, motif, salt) => ipcRenderer.invoke('portfolio:image:variant:preview', slug, motif, salt),
    imagePreview: (slug) => ipcRenderer.invoke('portfolio:image:preview', slug),
    imageStyleCatalog: () => ipcRenderer.invoke('portfolio:flux:styles'),
    fluxVariants: (slug) => ipcRenderer.invoke('portfolio:flux:variants', slug),
    generateFluxVariant: (slug, subject, style, mood) => ipcRenderer.invoke('portfolio:flux:generate', slug, subject, style, mood),
    chooseFluxVariant: (slug, seed) => ipcRenderer.invoke('portfolio:flux:choose', slug, seed),
    deleteFluxVariant: (slug, seed) => ipcRenderer.invoke('portfolio:flux:delete', slug, seed),
    fluxVariantPreview: (slug, seed, type) => ipcRenderer.invoke('portfolio:flux:preview', slug, seed, type),
    inventory: () => ipcRenderer.invoke('portfolio:inventory'),
    inventoryImage: (rel) => ipcRenderer.invoke('portfolio:inventory:image', rel),
    refreshInventory: () => ipcRenderer.invoke('portfolio:inventory:refresh'),
    chrome: () => ipcRenderer.invoke('portfolio:chrome'),
    pageMarkup: (slug) => ipcRenderer.invoke('portfolio:page-markup', slug),
    templates: () => ipcRenderer.invoke('portfolio:templates'),
    templateSource: (id) => ipcRenderer.invoke('portfolio:template:source', id),
    specimen: (id) => ipcRenderer.invoke('portfolio:template:specimen', id),
    renderTemplate: (id, data, options) => ipcRenderer.invoke('portfolio:template:render', id, data, options),
    planProject: (data) => ipcRenderer.invoke('portfolio:project:plan', data),
    reference: () => ipcRenderer.invoke('portfolio:reference'),
    referenceMarkup: (slug) => ipcRenderer.invoke('portfolio:reference:markup', slug)
  },
  activity: {
    list: () => ipcRenderer.invoke('activity:list'),
    timeline: (number, repo) => ipcRenderer.invoke('activity:timeline', number, repo),
    helpers: () => ipcRenderer.invoke('activity:helpers'),
    overview: () => ipcRenderer.invoke('activity:overview'),
    needsYou: () => ipcRenderer.invoke('activity:needsYou'),
    openTickets: () => ipcRenderer.invoke('activity:openTickets'),
    progress: () => ipcRenderer.invoke('activity:progress')
  },
  triggers: {
    // Fires when something the Activity tab shows has changed (file watch or GitHub ping).
    on: (callback) => {
      const listener = (_event, trigger) => callback(trigger)
      ipcRenderer.on('trigger', listener)
      return () => ipcRenderer.removeListener('trigger', listener)
    }
  },
  relations: {
    ticket: (repo, number) => ipcRenderer.invoke('relations:ticket', repo, number),
    doc: (project, path) => ipcRenderer.invoke('relations:doc', project, path),
    pr: (repo, number) => ipcRenderer.invoke('relations:pr', repo, number),
    context: (project) => ipcRenderer.invoke('relations:context', project)
  },
  boards: {
    list: () => ipcRenderer.invoke('boards:list'),
    load: (repo, source) => ipcRenderer.invoke('boards:load', repo, source),
    ticket: (repo, number) => ipcRenderer.invoke('boards:ticket', repo, number),
    input: (repo, number, body) => ipcRenderer.invoke('boards:input', repo, number, body),
    summary: (repo) => ipcRenderer.invoke('boards:summary', repo),
    completed: (repo) => ipcRenderer.invoke('boards:completed', repo)
  },
  sbirRegistration: {
    get: () => ipcRenderer.invoke('sbirRegistration:get'),
    setStep: (stepName, state) => ipcRenderer.invoke('sbirRegistration:setStep', stepName, state),
    submitDecisions: (answers) => ipcRenderer.invoke('sbirRegistration:submitDecisions', answers),
    onTrigger: (callback) => {
      const listener = (_event, trigger) => {
        if (trigger.topic === 'sbir') callback(trigger)
      }
      ipcRenderer.on('trigger', listener)
      return () => ipcRenderer.removeListener('trigger', listener)
    }
  }
})
