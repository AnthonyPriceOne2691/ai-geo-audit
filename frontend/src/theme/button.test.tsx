// Стили кнопок темы (Ч1.4г). Каскад CSS jsdom не считает, поэтому тест читает button.module.css с
// диска тем же разбором, что токены, и судит правила: что меняется под курсором и при нажатии, что
// перекрыто «меньше движения» и что задано только токенами.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { parseBlocks } from './tokens';

const HERE = dirname(fileURLToPath(import.meta.url));
const SOURCE = readFileSync(join(HERE, 'button.module.css'), 'utf8');
const rules = parseBlocks(SOURCE);
const tokens = parseBlocks(readFileSync(join(HERE, 'tokens.css'), 'utf8')).get(':root') ?? {};

const HOVER = '@media (hover: hover) ';
const REDUCED = '@media (prefers-reduced-motion: reduce) ';
// Кнопка, что откликается: не выключена и не в загрузке (F42).
const LIVE = ':not(:disabled, [data-disabled], [data-loading])';
const VARIANTS = ['default', 'filled', 'link'] as const;

const flat = (value: string | undefined): string => (value ?? '').replace(/\s+/g, ' ').trim();
const rule = (head: string): Record<string, string> => rules.get(head) ?? {};
const heads = [...rules.keys()];
const own = heads.filter((head) => !head.startsWith(REDUCED) && !head.startsWith('@keyframes'));

// Под курсором меняется только свет, тень, подложка, кромка и цвет; рамка и шрифт — нет (F41).
const HOVER_ALLOWED = new Set(['background-color', 'border-color', 'box-shadow', 'color']);

describe('стили кнопок — только токены', () => {
  it('F40: цветов, длительностей и кривых строкой в стилях кнопок нет — только переменные токенов', () => {
    // Комментарии и ссылки на токены не в счёт: имя `--audit-white` — не цвет строкой.
    const text = SOURCE.replace(/\/\*[\s\S]*?\*\//g, '').replace(/var\(--[\w-]+\)/g, 'var()');
    const found = [
      ...text.matchAll(/#[\da-f]{3,8}\b/gi),
      ...text.matchAll(/\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix)\(/gi),
      ...text.matchAll(/\b(?:white|black|red|blue|green|gray|grey|silver|navy)\b/gi),
      ...text.matchAll(/\b\d+(?:\.\d+)?m?s\b/g),
      ...text.matchAll(/\b(?:cubic-bezier|steps|linear)\(/g),
      // Масштаб — токеном, кроме начала и конца волны и подчёркивания: 0 и 1.
      ...text.matchAll(/scale[XY]?\(\s*(?![01]\s*\))[\d.]+/g),
    ].map((match) => match[0]);
    expect(found).toEqual([]);
  });
});

describe('под курсором', () => {
  const hovers = own.filter((head) => head.includes(':hover'));

  it('F41: отклик есть у каждого вида — правилом под курсором в @media (hover: hover)', () => {
    for (const variant of VARIANTS) {
      const mine = hovers.filter((head) => head.includes(`[data-variant='${variant}']`));
      expect(mine.length, variant).toBeGreaterThan(0);
    }
    expect(hovers.filter((head) => !head.startsWith(HOVER))).toEqual([]);
  });

  it('F41: под курсором рамка, поля, шрифт и масштаб кнопки не меняются', () => {
    const changed = hovers
      .filter((head) => !head.endsWith('::after') && !head.endsWith('::before'))
      .flatMap((head) => Object.keys(rule(head)).map((name) => `${head} → ${name}`))
      .filter((entry) => !HOVER_ALLOWED.has(entry.split(' → ')[1] ?? ''));
    expect(changed).toEqual([]);
  });

  it('F41: украшения под курсором — блик и подчёркивание; рамку меняет только своё украшение', () => {
    const glare = rule(`${HOVER}.root${LIVE}[data-variant='filled']:hover::after`);
    const underline = rule(`${HOVER}.root${LIVE}[data-variant='link']:hover::after`);
    expect(flat(glare['transform'])).toBe('translateX(130%)');
    expect(flat(underline['transform'])).toBe('scaleX(1)');
  });

  it('F41: кольцо фокуса с клавиатуры — токен ring, и под курсором его никто не снимает', () => {
    expect(flat(rule('.root:focus-visible')['outline'])).toBe('2px solid var(--audit-ring)');
    const removed = hovers.filter((head) => 'outline' in rule(head));
    expect(removed).toEqual([]);
  });
});

describe('нажатие', () => {
  it('F42: нажатие вдавливает до токена 0,96 за 70 мс — только у кнопки, что откликается', () => {
    const press = rule(`.root${LIVE}:active`);
    expect(flat(press['transform'])).toBe('scale(var(--audit-press-scale))');
    expect(flat(press['transition-duration']).split(', ').at(-1)).toBe('var(--audit-motion-press)');
    expect([tokens['--audit-press-scale'], tokens['--audit-motion-press']]).toEqual([
      '0.96',
      '70ms',
    ]);
    // Других правил нажатия нет: выключенная и загружающаяся кнопка не вдавливается.
    expect(own.filter((head) => head.includes(':active'))).toEqual([`.root${LIVE}:active`]);
  });

  // Без своей кривой нажатие берёт кривую перехода корня — пружину, и вдавливание проскакивает
  // 0,96 (проба 2026-12-02). Правило нажатия ставит общую кривую вместе со своими 70 мс.
  it('F42, F50: отпускание — пружиной за 420 мс, нажатие — общей кривой; пружина — только у отпускания', () => {
    const moves = flat(rule('.root')['transition']).split(', ');
    expect(moves.at(-1)).toBe('transform var(--audit-motion-release) var(--audit-motion-spring)');
    const springs = own.filter((head) => JSON.stringify(rule(head)).includes('motion-spring'));
    expect(springs).toEqual(['.root']);
    const press = rule(`.root${LIVE}:active`);
    expect(flat(press['transition-timing-function'])).toBe('var(--audit-motion-ease)');
    expect(tokens['--audit-motion-release']).toBe('420ms');
  });

  it('F42: под курсором и при наведении у выключенной и загружающейся кнопки нет света', () => {
    const hovers = own.filter((head) => head.includes(':hover'));
    expect(hovers.length).toBeGreaterThan(0);
    expect(hovers.filter((head) => !head.includes(`.root${LIVE}`))).toEqual([]);
  });
});

describe('волна', () => {
  it('F43: волна — круг цвета подписи силой токена, не ловит указатель и уходит за токен 600 мс', () => {
    const wave = rule('.ripple');
    expect({
      pointer: wave['pointer-events'],
      radius: wave['border-radius'],
      fill: wave['background-color'],
      strength: wave['opacity'],
    }).toEqual({
      pointer: 'none',
      radius: '50%',
      fill: 'currentColor',
      strength: 'var(--audit-ripple-strength)',
    });
    expect(flat(wave['animation'])).toMatch(/^\S+ var\(--audit-motion-ripple\) /);
    expect([tokens['--audit-ripple-strength'], tokens['--audit-motion-ripple']]).toEqual([
      '0.2',
      '600ms',
    ]);
  });
});

describe('меньше движения', () => {
  it('F44: масштаб кнопки и проход блика перекрыты «меньше движения» — тем же правилом', () => {
    // Движение — масштаб кнопки и проход блика. Подчёркивание ссылки появляется, а не движется: его
    // переход — токеном, и при «меньше движения» оно встаёт сразу.
    const moves = (head: string): boolean =>
      /\bscale\(|translate/.test(rule(head)['transform'] ?? '');
    const moving = own.filter(
      (head) => (head.includes(':hover') || head.includes(':active')) && moves(head),
    );
    expect(moving.length).toBeGreaterThan(0);
    const bare = (head: string): string => head.replace(HOVER, '');
    const open = moving.filter((head) => {
      const twin = rule(`${REDUCED}${bare(head)}`)['transform'];
      return twin === undefined || twin === rule(head)['transform'];
    });
    expect(open).toEqual([]);
  });

  it('F44: движение самой кнопки Mantine — слой загрузки и подпись — без перехода', () => {
    const calm = [...rules].find(
      ([head]) => head.startsWith(REDUCED) && head.includes('.root::before'),
    );
    const listed = (calm?.[0] ?? '').replace(REDUCED, '').split(', ');
    expect(listed).toEqual(expect.arrayContaining(['.root', '.root::before', '.inner', '.ripple']));
    expect([calm?.[1]['transition'], calm?.[1]['animation']]).toEqual(['none', 'none']);
  });

  it('F44: длительности кнопок — токены движения: их обнуляет тот же блок, что 120, 180 и 260 мс', () => {
    const used = new Set(SOURCE.match(/var\(--audit-motion-[\w-]+\)/g));
    const reduced =
      parseBlocks(readFileSync(join(HERE, 'tokens.css'), 'utf8')).get(
        '@media (prefers-reduced-motion: reduce) :root',
      ) ?? {};
    const durations = [...used]
      .map((ref) => ref.slice(4, -1))
      .filter((name) => /^\d+m?s$/.test(tokens[name] ?? ''));
    expect(durations.length).toBeGreaterThan(3);
    expect(durations.filter((name) => reduced[name] !== '0ms')).toEqual([]);
  });
});
