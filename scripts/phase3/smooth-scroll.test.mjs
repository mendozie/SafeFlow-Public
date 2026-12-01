import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { stripTypeScriptTypes } from 'node:module'
import { runInNewContext } from 'node:vm'

// Execute the production hook against browser-boundary doubles. In particular,
// integer scroll positions model the rounding that can stall a RAF animation.
const source = stripTypeScriptTypes(readFileSync(new URL('../../design/phase1/components/src/workspace/use-smooth-scroll.ts', import.meta.url), 'utf8'))
  .replace(/^import .*$/gm, '')
  .replace('export function useSmoothScroll', 'function useSmoothScroll')

function browser({ reduced = false, locked = false } = {}) {
  let sequence = 0, time = 0, dispose, notifyMotion
  const frames = new Map(), listeners = new Map()
  const window = {
    scrollY: 0,
    scrollTo: ({ top }) => { if (!locked) window.scrollY = Math.round(top) },
    addEventListener: (name, handler) => listeners.set(name, handler),
    removeEventListener: name => listeners.delete(name),
  }
  class Element {
    constructor(kind, nested = false) { this.kind = kind; this.nested = nested; this.scrollHeight = nested ? 500 : 0; this.clientHeight = 100; this.parentElement = null }
    matches() { return this.kind === 'input' }
  }
  const context = {
    window, document: { documentElement: { scrollHeight: 2000 }, body: {} }, innerHeight: 800,
    useEffect: setup => { dispose = setup() },
    isMotionReduced: () => reduced,
    subscribeMotion: callback => { notifyMotion = callback; return () => {} },
    matchMedia: () => ({ matches: reduced }),
    performance: { now: () => time },
    requestAnimationFrame: callback => { frames.set(++sequence, callback); return sequence },
    cancelAnimationFrame: id => frames.delete(id),
    Element, getComputedStyle: element => ({ overflowY: element.nested ? 'auto' : 'visible' }),
  }
  runInNewContext(source + '\nuseSmoothScroll()', context)
  return {
    window, frames, Element,
    wheel(overrides = {}) {
      let prevented = false
      listeners.get('wheel')({ target: null, deltaY: 100, deltaX: 0, deltaMode: 0, cancelable: true, preventDefault: () => { prevented = true }, ...overrides })
      return prevented
    },
    step(count = 1) {
      for (let index = 0; index < count; index++) {
        time += 16
        const pending = [...frames.values()]
        frames.clear()
        pending.forEach(callback => callback(time))
      }
    },
    reduce() { reduced = true; notifyMotion() },
    navigate() { listeners.get('hashchange')() },
    dispose: () => dispose(),
  }
}

test('rounded page scrolling reaches its target and stops requesting frames', () => {
  const page = browser()
  assert.equal(page.wheel(), true)
  page.step(300)
  assert.equal(page.frames.size, 0, 'one wheel event must not create an unbounded RAF chain')
  assert.equal(page.window.scrollY, 100)
  page.dispose()
})

test('a locked document cannot sustain a RAF chain', () => {
  const page = browser({ locked: true })
  page.wheel()
  page.step(300)
  assert.equal(page.frames.size, 0)
  page.dispose()
})

test('motion changes and navigation cancel pending page movement', () => {
  for (const action of ['reduce', 'navigate', 'dispose']) {
    const page = browser()
    page.wheel()
    page.step(1)
    const position = page.window.scrollY
    page[action]()
    page.step(20)
    assert.equal(page.frames.size, 0)
    assert.equal(page.window.scrollY, position)
  }
})

test('reduced motion, editing, nested scroll and fine touchpad deltas remain native', () => {
  const reduced = browser({ reduced: true })
  assert.equal(reduced.wheel(), false)
  assert.equal(reduced.frames.size, 0)
  reduced.dispose()
  const page = browser()
  for (const event of [{ deltaY: 5.5 }, { ctrlKey: true }, { target: new page.Element('input') }, { target: new page.Element('div', true) }]) {
    assert.equal(page.wheel(event), false)
    assert.equal(page.frames.size, 0)
  }
  page.dispose()
})
