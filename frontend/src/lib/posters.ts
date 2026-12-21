import { renderSVG } from 'uqr'
import { inviteLink } from './derive'

const escapeHtml = (s: string) => s.replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`)

/** Hoja imprimible con un QR por zona: quien lo escanea avisa ya situado. */
export function posterSheet(
  venue: string,
  bot: string,
  zones: readonly { id: string; name: string }[],
): string {
  const cards = zones.map((z) => {
    const svg = renderSVG(inviteLink(bot, `z-${z.id}`) as string, { border: 2 })
    return `<article><h2>${escapeHtml(z.name)}</h2>${svg}<p><b>¿Necesitas ayuda?</b><br>Escanea y avisa</p></article>`
  })
  return `<!doctype html><html lang="es"><meta charset="utf-8"><title>Carteles QR · ${escapeHtml(venue)}</title>
<style>body{font-family:system-ui,sans-serif;margin:1cm;display:grid;grid-template-columns:repeat(2,1fr);gap:1cm;text-align:center}
article{break-inside:avoid;border:1px solid #999;border-radius:8px;padding:.6cm}h2{margin:0 0 .3cm}svg{width:7cm;height:7cm}p{font-size:14pt;margin:.3cm 0 0}
button{grid-column:1/-1;padding:.5cm;font-size:14pt}@media print{button{display:none}}</style>
<button onclick="print()">Imprimir</button>${cards.join('')}</html>`
}
