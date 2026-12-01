// Волна от точки нажатия у кнопок темы (F43, F44). Один слушатель на документе даёт её каждой
// кнопке Mantine с классом темы: CSS точки нажатия не знает, а псевдоэлементы кнопки заняты
// бликом, подчёркиванием и загрузкой Mantine. Вид и анимация волны — класс `ripple` в стилях.
import classes from './button.module.css';

// Имена классов есть в файле стилей, а тип модуля стилей у Vite — словарь строк: без приведения
// каждое имя было бы `string | undefined`.
const { root, ripple } = classes as Readonly<Record<'root' | 'ripple', string>>;

const BUTTON = `.${root}`;
/** Выключенная и загружающаяся кнопка волны не даёт — как нажатия и света (F42, F43). */
const INERT = ':disabled, [data-disabled], [data-loading]';
const REDUCE_QUERY = '(prefers-reduced-motion: reduce)';
/** Диаметр волны — 2,2 большей стороны кнопки (F43), как в образце владельца. */
const RIPPLE_SCALE = 2.2;
/** Срок волны: анимация — 600 мс токеном в стилях, а уходит волна не позже 650 мс от нажатия
 *  (F43), даже если конца анимации не было: анимацию сняли стили или кнопку спрятали. */
const RIPPLE_DEADLINE_MS = 650;

/** Волна в кнопке под точкой нажатия. «Меньше движения» читается здесь, в момент нажатия:
 *  настройку меняет система, и кнопка следует ей со следующего нажатия (F44). */
function spawn(event: MouseEvent): void {
  // Цель — не всегда элемент: событие могли пустить в сам документ, а у него нет `closest`.
  if (!(event.target instanceof Element)) return;
  const button = event.target.closest(BUTTON);
  if (!button || button.matches(INERT) || window.matchMedia(REDUCE_QUERY).matches) return;
  const rect = button.getBoundingClientRect();
  const diameter = Math.max(rect.width, rect.height) * RIPPLE_SCALE;
  const wave = button.ownerDocument.createElement('span');
  wave.className = ripple;
  // Волна — украшение: чтецу экрана её нет (F43).
  wave.setAttribute('aria-hidden', 'true');
  wave.style.width = `${diameter}px`;
  wave.style.height = `${diameter}px`;
  wave.style.left = `${event.clientX - rect.left - diameter / 2}px`;
  wave.style.top = `${event.clientY - rect.top - diameter / 2}px`;
  button.append(wave);
  const timer = setTimeout(() => wave.remove(), RIPPLE_DEADLINE_MS);
  // Конец своей анимации: событие с волны, а не с кнопки — у блика кнопки своё `animationend`.
  // Второго конца не бывает: первый волну и снимает.
  wave.addEventListener('animationend', () => {
    clearTimeout(timer);
    wave.remove();
  });
}

/** Ставит волну кнопкам темы в документе одним слушателем `pointerdown`: нажатие с клавиатуры
 *  волны не даёт (F43). Возвращает снятие слушателя. Слушатель — одна функция на модуль: вторая
 *  установка на тот же документ второго слушателя не добавит, и волна на нажатие — одна; снятие
 *  любой из установок снимает этот общий слушатель. */
export function installRipple(doc: Document = document): () => void {
  doc.addEventListener('pointerdown', spawn);
  return () => {
    doc.removeEventListener('pointerdown', spawn);
  };
}
