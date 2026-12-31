// Colors for the Appearance dialog: the palette by formula, and hue, saturation, brightness.
const hex2 = v => Math.round(Math.max(0, Math.min(1, v)) * 255).toString(16).padStart(2, '0');
export const toHex = rgb => '#' + rgb.map(hex2).join('');
export const fromHex = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);

export function longHex(value) {
  const m = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(value.trim());
  return m && '#' + (m[1].length === 3 ? [...m[1]].map(c => c + c).join('') : m[1]).toLowerCase();
}

function oklch(l, c, h) {
  const a = c * Math.cos(h * Math.PI / 180), b = c * Math.sin(h * Math.PI / 180);
  const [L, M, S] = [l + 0.3963377774 * a + 0.2158037573 * b, l - 0.1055613458 * a - 0.0638541728 * b, l - 0.0894841775 * a - 1.2914855480 * b].map(v => v ** 3);
  const linear = [4.0767416621 * L - 3.3077115913 * M + 0.2309699292 * S, -1.2684380046 * L + 2.6097574011 * M - 0.3413193965 * S,
    -0.0041960863 * L - 0.7034186147 * M + 1.7076147010 * S];
  return linear;
}
const encode = v => v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055;
// The strongest color of that lightness and hue that a screen can show, up to chroma c.
function shown(l, c, h) {
  let rgb = oklch(l, c, h);
  while (c > 0 && rgb.some(v => v < -0.0005 || v > 1.0005)) rgb = oklch(l, c -= 0.004, h);
  return toHex(rgb.map(v => encode(Math.max(0, v))));
}

// Seven rows from light to dark; columns: neutral, warm, and cool gray, then eight hues.
const HUES = [28, 60, 92, 138, 180, 250, 290, 325];
export const PALETTE = [0.9, 0.81, 0.72, 0.63, 0.53, 0.43, 0.33].map(l => [
  shown(l, 0, 0), shown(l, 0.018, 85), shown(l, 0.018, 245), ...HUES.map(h => shown(l, 0.19 - Math.abs(l - 0.6) * 0.32, h))]);

export function toHsv([r, g, b]) {
  const v = Math.max(r, g, b), d = v - Math.min(r, g, b);
  const h = !d ? 0 : v === r ? ((g - b) / d + 6) % 6 : v === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, v && d / v, v];
}
export function fromHsv([h, s, v]) {
  return [5, 3, 1].map(n => { const k = (n + h / 60) % 6; return v - v * s * Math.max(0, Math.min(k, 4 - k, 1)); });
}
