import { expect, test } from 'vitest'
import type { Doc } from './api'
import { day, money, progress, quantity } from './format'

test.each([['1234567.5', '1,234,567.50'], ['-20', '-20.00'], ['0.1250', '0.125'], ['99999999999999.99', '99,999,999,999,999.99'], [null, ''], ['abc', 'abc']])(
  'money %s reads %s', (v, out) => expect(money(v)).toBe(out))

test('dates are written out so the month cannot be mistaken', () => expect(day('2024-04-03')).toBe('3 Apr 2024'))
test('quantities lose their trailing zeros', () => expect([quantity('2.00'), quantity('1.50'), quantity('10')]).toEqual(['2', '1.5', '10']))
test('progress counts pages', () =>
  expect(progress({ status: 'reading', pages_read: 412, page_count: 1000 } as Doc)).toBe('Reading page 413 of 1000'))
