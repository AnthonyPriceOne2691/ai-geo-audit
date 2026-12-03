// Волна от точки нажатия (F43, F44) — без отрисовки приложения и Mantine: гейт порч TS гоняет эти
// тесты на каждой порче волны, и они должны быть лёгкими (L239). Кнопка темы — элемент с классом
// темы в документе jsdom. В jsdom 25 нет PointerEvent: нажатие — MouseEvent с именем
// `pointerdown` и координатами; размеры элементов там нулевые — прямоугольник кнопки задаёт тест.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import classes from './button.module.css';
import { installRipple } from './ripple';

// Модуль стилей в Vitest — заглушка: на каждое имя класса — своё постоянное имя.
const { root, ripple } = classes as Readonly<Record<'root' | 'ripple', string>>;
const REDUCE_QUERY = '(prefers-reduced-motion: reduce)';
/** Срок волны: анимация идёт 600 мс, а уходит волна не позже 650 мс от нажатия. */
const DEADLINE_MS = 650;

const uninstalls: (() => void)[] = [];

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  for (const uninstall of uninstalls.splice(0)) uninstall();
  vi.useRealTimers();
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

/** Слушатель волны на документе; после теста снимается. */
function install(): () => void {
  const uninstall = installRipple();
  uninstalls.push(uninstall);
  return uninstall;
}

/** Кнопка темы, как у Mantine, — подпись внутри; прямоугольник 100 × 40 с углом в (10, 20). */
function themedButton(): { button: HTMLButtonElement; label: HTMLSpanElement } {
  const button = document.createElement('button');
  button.className = root;
  const label = document.createElement('span');
  label.textContent = 'Проверить';
  button.append(label);
  button.getBoundingClientRect = () => new DOMRect(10, 20, 100, 40);
  document.body.append(button);
  return { button, label };
}

/** Нажатие указателем в точке окна. */
function press(target: EventTarget, clientX = 60, clientY = 30): void {
  target.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX, clientY }));
}

function waves(where: ParentNode): NodeListOf<HTMLElement> {
  return where.querySelectorAll<HTMLElement>(`.${ripple}`);
}

/** Волна в элементе — после сверки их числа: красное даёт сверка, а не обращение к пустоте. */
function firstWave(where: ParentNode): HTMLElement {
  const wave = where.querySelector<HTMLElement>(`.${ripple}`);
  if (!wave) throw new Error('волны нет');
  return wave;
}

/** Длина из стиля числом: «-60px» → −60; без `px` — NaN, и сверка с числом краснеет. */
function px(length: string): number {
  return length.endsWith('px') ? Number(length.slice(0, -2)) : Number.NaN;
}

/** Система просит меньше движения: `matchMedia` отвечает «совпало» только на этот запрос. Вернуть
 *  систему — `mockRestore()` у ответа. */
function reduceMotion() {
  const media = window.matchMedia.bind(window);
  return vi.spyOn(window, 'matchMedia').mockImplementation((query) => ({
    ...media(query),
    matches: query === REDUCE_QUERY,
  }));
}

describe('F43: волна от точки нажатия', () => {
  it('F43: одна волна в кнопке, центр — в точке нажатия, диаметр — 2,2 большей стороны', () => {
    install();
    const { button, label } = themedButton();
    // Нажимают обычно по подписи: волна встаёт в саму кнопку.
    press(label, 60, 30);
    expect(waves(document)).toHaveLength(1);
    const wave = firstWave(document);
    expect(wave.parentElement).toBe(button);
    expect(wave.tagName).toBe('SPAN');
    // Большая сторона — 100: диаметр 220. Центр — в точке (60, 30), то есть в (50, 10) от угла
    // кнопки; угол волны — на радиус 110 левее и выше.
    expect(px(wave.style.width)).toBeCloseTo(220, 6);
    expect(px(wave.style.height)).toBeCloseTo(220, 6);
    expect(px(wave.style.left)).toBeCloseTo(-60, 6);
    expect(px(wave.style.top)).toBeCloseTo(-100, 6);
  });

  it('F43: волна скрыта от чтеца экрана', () => {
    install();
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(1);
    expect(firstWave(button).getAttribute('aria-hidden')).toBe('true');
  });

  it('F43: вторая установка слушателя волн не удваивает', () => {
    install();
    install();
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(1);
  });
});

describe('F43: волна не копится', () => {
  it('F43: волна уходит по концу своей анимации, а не чужой', () => {
    install();
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(1);
    // Конец анимации самой кнопки — блика — волну не снимает.
    button.dispatchEvent(new Event('animationend', { bubbles: true }));
    expect(waves(button)).toHaveLength(1);
    firstWave(button).dispatchEvent(new Event('animationend', { bubbles: true }));
    expect(waves(button)).toHaveLength(0);
    // Срок волны снят вместе с ней: висящего таймера на удалённый узел не остаётся.
    expect(vi.getTimerCount()).toBe(0);
  });

  it('F43: без конца анимации волна уходит через 650 мс, не раньше', () => {
    install();
    const { button } = themedButton();
    press(button);
    vi.advanceTimersByTime(DEADLINE_MS - 1);
    expect(waves(button)).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(waves(button)).toHaveLength(0);
  });

  it('F43: 20 нажатий подряд — после срока волн в кнопке нет', () => {
    install();
    const { button, label } = themedButton();
    const before = button.outerHTML;
    for (let i = 0; i < 20; i += 1) press(label, 15 + i * 4, 25 + i);
    // Каждое нажатие — своя волна, пока не вышел её срок.
    expect(waves(button)).toHaveLength(20);
    vi.advanceTimersByTime(DEADLINE_MS);
    // Кнопка — как до нажатий: волн в ней нет, подпись на месте.
    expect(button.outerHTML).toBe(before);
    // И сроков в очереди не осталось: убирать больше нечего.
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('F43: когда волны нет', () => {
  it('F43: у выключенной и загружающейся кнопки волны нет', () => {
    install();
    const disabled = themedButton().button;
    disabled.disabled = true;
    // Признаки Mantine: `data-disabled` — выключенная без атрибута `disabled` (кнопка-ссылка,
    // кнопка под подсказкой), `data-loading` — кнопка в загрузке.
    const marked = themedButton().button;
    marked.setAttribute('data-disabled', 'true');
    const loading = themedButton().button;
    loading.setAttribute('data-loading', 'true');
    const inert = [disabled, marked, loading];
    for (const button of inert) press(button);
    expect(inert.map((button) => waves(button).length)).toEqual([0, 0, 0]);
    // Такая же кнопка без этих признаков волну даёт.
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(1);
  });

  it('F43: с клавиатуры волны нет — пробел, Enter и щелчок без нажатия указателем', () => {
    install();
    const { button } = themedButton();
    button.focus();
    for (const key of [' ', 'Enter']) {
      button.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
      button.dispatchEvent(new KeyboardEvent('keyup', { key, bubbles: true }));
    }
    button.click();
    expect(waves(button)).toHaveLength(0);
    press(button);
    expect(waves(button)).toHaveLength(1);
  });

  it('F43: нажатие мимо кнопки темы ничего не меняет и не бросает', () => {
    install();
    const plain = document.createElement('button');
    plain.textContent = 'Без темы';
    document.body.append(plain);
    const { button } = themedButton();
    const before = document.documentElement.outerHTML;
    // Своё событие `error` окна: исключение слушателя jsdom отдаёт им, а не вызову `dispatchEvent`.
    const errors: unknown[] = [];
    const keep = (event: ErrorEvent) => errors.push(event.error);
    window.addEventListener('error', keep);
    press(plain);
    press(document.body);
    // Цель — сам документ, не элемент.
    press(document);
    window.removeEventListener('error', keep);
    expect(errors).toEqual([]);
    expect(document.documentElement.outerHTML).toBe(before);
    press(button);
    expect(waves(document)).toHaveLength(1);
  });

  it('F43: после снятия слушателя нажатие волны не даёт', () => {
    const uninstall = install();
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(1);
    uninstall();
    // Волна, что уже идёт, уходит в свой срок и без слушателя.
    vi.advanceTimersByTime(DEADLINE_MS);
    press(button);
    expect(waves(button)).toHaveLength(0);
  });
});

describe('F44: «меньше движения» читается в момент нажатия', () => {
  it('F44: при «меньше движения» в момент нажатия волны нет', () => {
    const system = reduceMotion();
    install();
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(0);
    // Настройку сняли — волна есть со следующего нажатия, без новой установки.
    system.mockRestore();
    press(button);
    expect(waves(button)).toHaveLength(1);
  });

  it('F44: «меньше движения» включили после установки — следующее нажатие без волны', () => {
    install();
    const { button } = themedButton();
    press(button);
    expect(waves(button)).toHaveLength(1);
    reduceMotion();
    press(button);
    // Первая волна ещё идёт; второй нет.
    expect(waves(button)).toHaveLength(1);
  });
});
