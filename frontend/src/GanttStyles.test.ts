import { readdirSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// jsdom does not apply forced colors, so this reads the rule itself. The browser check is
// scripts/keyboard_acceptance.py with INDOFLOW_FORCED_COLORS=active.
const css = readFileSync('src/Gantt.css', 'utf-8')
const forced = css.slice(css.indexOf('@media (forced-colors: active)'))

describe('timeline focus in forced colors', () => {
  it('gives a focused late bar a solid outline, unlike its dashed late outline', () => {
    // Late bars use `.gantt-bar.is-late:not(.is-dim)`, so the focus rule must name the class too.
    expect(css).toMatch(/\.gantt-bar\.is-late:not\(\.is-dim\)\s*{\s*outline: 2px dashed/)
    expect(forced).toMatch(/\.gantt-bar\.is-late:focus-visible\s*{\s*outline: 3px solid Highlight;/)
  })
})

describe('timeline stage headings', () => {
  it('are not restyled by a rule from the page around the timeline', () => {
    // A margin from a page rule once pushed every stage name under the first machine row.
    const headings = ['optimizer-results', 'lab-result'].map((page) => {
      const root = document.createElement('div')
      root.innerHTML = `<div class="${page}"><section class="panel"><div class="gantt-panel">
        <div class="gantt"><div class="gantt-body"><section><h3>Molding</h3></section></div></div>
        </div></section></div>`
      return root.querySelector('h3')!
    })
    const reaching = readdirSync('src')
      .filter((file) => file.endsWith('.css') && file !== 'Gantt.css')
      .flatMap((file) =>
        [
          ...readFileSync(`src/${file}`, 'utf-8')
            .replace(/\/\*[\s\S]*?\*\//g, '')
            .matchAll(/([^{}]+)\{/g),
        ]
          .flatMap(([, selectors]) => selectors.split(','))
          .map((selector) => selector.trim())
          .filter((selector) => /\bh3\b/.test(selector) && !selector.includes('::'))
          .filter((selector) => headings.some((heading) => heading.matches(selector)))
          .map((selector) => `${file}: ${selector}`),
      )
    expect(reaching).toEqual([])
  })
})
