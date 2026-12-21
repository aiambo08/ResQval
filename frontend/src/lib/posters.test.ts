import { expect, it } from 'vitest'
import { posterSheet } from './posters'

it('un cartel con QR por zona, con los nombres escapados', () => {
  const html = posterSheet('Festival', 'mi_bot', [
    { id: 'vip', name: 'Zona <VIP>' },
    { id: 'sector_101', name: 'Sector 101' },
  ])
  expect(html.match(/<svg/g)).toHaveLength(2)
  expect(html).toContain('Zona &#60;VIP&#62;')
  expect(html).not.toContain('<VIP>')
})
