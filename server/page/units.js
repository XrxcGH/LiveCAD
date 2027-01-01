// Millimeters and grams, or inches and pounds: what the window shows and accepts. The model is always in millimeters.
import { store } from './ui.js';

const INCH = 25.4, POUND = 453.59237;
let inches = store('cad-units') === 'in';
export const inInches = () => inches;
export function setInches(on) { inches = on; store('cad-units', on ? 'in' : 'mm'); }

// Never "-0", and with `fixed` always the same number of decimals, so that points line up.
export const num = (n, digits = 2, fixed = false) => (Math.abs(n) < 0.5 / 10 ** digits ? 0 : n)
  .toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: fixed ? digits : 0 });

// Each answers [number, unit].
export const length = mm => inches ? [num(mm / INCH, 3, true), 'in'] : [num(mm, 2, true), 'mm'];
export const area = v => inches ? [num(v / INCH ** 2, 3, true), 'in²'] : [num(v, 1, true), 'mm²'];
export const volume = v => inches ? [num(v / INCH ** 3, 3, true), 'in³'] : [num(v, 0), 'mm³'];
// `like` gives the unit and the decimals, for two that are read side by side.
export const mass = (g, more = 0, like = g) => inches ? [num(g / POUND, (like < 45 ? 4 : 3) + more, true), 'lb']
  : like < 1000 ? [num(g, (like < 10 ? 2 : 1) + more, true), 'g'] : [num(g / 1000, 3 + more, true), 'kg'];
export const density = d => inches ? [num(d * INCH ** 3 / POUND, 4, true), 'lb/in³'] : [num(d, 3), 'g/cm³'];
export const degrees = a => [num(a, 2, true), '°'];
export const words = ([value, unit]) => unit === '°' ? value + unit : `${value} ${unit}`;
export const size = box => words([[0, 1, 2].map(i => length(box[1][i] - box[0][i])[0]).join(' × '), length(0)[1]]);

// For fields: the number to show, and back from what was typed.
const round = (v, digits) => Math.round(v * 10 ** digits) / 10 ** digits || 0;
export const lengthField = mm => round(inches ? mm / INCH : mm, 3);
export const fromLength = text => (Number(text) || 0) * (inches ? INCH : 1);
export const densityField = d => d == null ? '' : round(inches ? d * INCH ** 3 / POUND : d, 4);
export const fromDensity = text => Number(text) * (inches ? POUND / INCH ** 3 : 1);
