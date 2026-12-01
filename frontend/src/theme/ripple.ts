// Волна от точки нажатия (F43, F44) — заготовка красного коммита: вход тот же, поведения нет.
// Тесты `ripple.test.ts` падают на своих ожиданиях, а не на импорте (L170, L199).
export function installRipple(_doc: Document = document): () => void {
  return () => undefined;
}
