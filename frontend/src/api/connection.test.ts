// Проверка связи (Ч1.4д), F28 у самой функции: отмена вызывающего уходит броском её причиной и
// итогом «нет связи» не становится. Тест экрана этого не видит: результат отменённого запроса
// TanStack отбрасывает, — поэтому порча `instanceof ApiError` → `true` жила.
import { describe, expect, it } from 'vitest';

import { answer } from '../test/server';

import { checkConnection } from './connection';

const silence = (): Promise<Response> => new Promise<Response>(() => undefined);

describe('проверка связи', () => {
  it('F28: отмена вызывающего — бросок её причиной, а не итог «нет связи»', async () => {
    answer('GET', '/api/health', silence);
    const own = new AbortController();
    const run = checkConnection(own.signal);
    own.abort();
    await expect(run).rejects.toBe(own.signal.reason);
  });
});
