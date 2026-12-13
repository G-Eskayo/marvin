import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'
import * as acorn from 'acorn'

// marvin#1731: onRepoChanged (module level) used `githubFeed`, a const inside the server's startup callback. Every
// GitHub change threw "githubFeed is not defined", killed the merge server and restarted every merge in progress, for
// 8 days. This checks the whole file for that kind of slip: each name a module-level function reads must be declared
// where that function can see it (module scope, its own params and body, or a JavaScript/Node global).
const FILE = path.resolve(import.meta.dirname, '..', 'webhook-server', 'index.js')

function declaredIn(node, out = new Set()) {
  const add = (p) => {
    if (!p) return
    if (p.type === 'Identifier') out.add(p.name)
    else if (p.type === 'ObjectPattern') p.properties.forEach((q) => add(q.type === 'RestElement' ? q.argument : q.value))
    else if (p.type === 'ArrayPattern') p.elements.forEach(add)
    else if (p.type === 'AssignmentPattern') add(p.left)
    else if (p.type === 'RestElement') add(p.argument)
  }
  const walk = (n) => {
    if (!n || typeof n.type !== 'string') return
    if (n.type === 'VariableDeclarator') add(n.id)
    if ((n.type === 'FunctionDeclaration' || n.type === 'ClassDeclaration') && n.id) out.add(n.id.name)
    if (n.type.includes('Function')) n.params.forEach(add)
    if (n.type === 'CatchClause') add(n.param)
    if (n.type === 'ImportSpecifier' || n.type === 'ImportDefaultSpecifier' || n.type === 'ImportNamespaceSpecifier') out.add(n.local.name)
    for (const k of Object.keys(n)) {
      const v = n[k]
      if (Array.isArray(v)) v.forEach(walk)
      else if (v && typeof v.type === 'string') walk(v)
    }
  }
  walk(node)
  return out
}

function readsIn(node, out = new Set()) {
  const walk = (n, parent, key) => {
    if (!n || typeof n.type !== 'string') return
    if (n.type === 'Identifier') {
      const isProp = parent && ((parent.type === 'MemberExpression' && key === 'property' && !parent.computed) ||
        (parent.type === 'Property' && key === 'key' && !parent.computed) || (parent.type === 'MethodDefinition' && key === 'key') ||
        parent.type === 'LabeledStatement' || parent.type === 'BreakStatement' || parent.type === 'ContinueStatement')
      if (!isProp) out.add(n.name)
      return
    }
    for (const k of Object.keys(n)) {
      const v = n[k]
      if (Array.isArray(v)) v.forEach((c) => walk(c, n, k))
      else if (v && typeof v.type === 'string') walk(v, n, k)
    }
  }
  walk(node)
  return out
}

function topLevel(ast) {
  const out = new Set()
  for (const s of ast.body) {
    if (s.type === 'ImportDeclaration') s.specifiers.forEach((x) => out.add(x.local.name))
    else if (s.type === 'VariableDeclaration') declaredIn({ type: 'Program', body: s.declarations }, out)
    else if ((s.type === 'FunctionDeclaration' || s.type === 'ClassDeclaration') && s.id) out.add(s.id.name)
    else if (s.type === 'ExportNamedDeclaration' && s.declaration) {
      const d = s.declaration
      if (d.id) out.add(d.id.name)
      else if (d.declarations) declaredIn({ type: 'Program', body: d.declarations }, out)
    }
  }
  return out
}

export function unseenNames(source) {
  const ast = acorn.parse(source, { ecmaVersion: 'latest', sourceType: 'module' })
  const module = topLevel(ast)
  const globals = new Set([...Object.getOwnPropertyNames(globalThis), 'undefined', 'arguments', 'this', 'process', 'Buffer', 'console', 'URL'])
  const out = []
  for (const s of ast.body) {
    const fn = s.type === 'FunctionDeclaration' ? s : (s.type === 'ExportNamedDeclaration' && s.declaration?.type === 'FunctionDeclaration' ? s.declaration : null)
    if (!fn) continue
    const own = declaredIn(fn)
    for (const name of readsIn(fn.body)) if (!module.has(name) && !own.has(name) && !globals.has(name)) out.push(`${fn.id.name}: ${name}`)
  }
  return out
}

describe('merge server index.js scope (marvin#1731)', () => {
  it('every name a module-level function reads is declared where it can see it', () => {
    expect(unseenNames(readFileSync(FILE, 'utf-8'))).toEqual([])
  })

  it('catches the 2026-12-04 slip: a const inside a callback read from a module-level function', () => {
    const src = `function onChange(r) { feed?.refresh(r) }\nserver.listen(1, () => { const feed = make() })\nconst server = {}\nfunction make() {}`
    expect(unseenNames(src)).toEqual(['onChange: feed'])
  })

  it('does not flag params, locals, imports, module consts, globals or property names', () => {
    const src = `import { a } from 'x'\nconst b = 1\nfunction f(c, { d }) { const e = [a, b, c, d, Math.max, JSON, console]; try {} catch (err) { err.x } return e.length + obj.prop }\nconst obj = {}`
    expect(unseenNames(src)).toEqual([])
  })
})
