// Aba Cobre: as cores e a tabela da corrente nas pistas (dados de POST /cobre, corrente_cobre.py).
// O desenho em 3D é no app.js; as contas são todas do servidor.

const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const virgula = (x, c) => x.toFixed(c).replace(".", ",");
const casas = (x) => (x >= 100 ? 0 : x >= 10 ? 1 : 2);

// Um troço vem em lista: [net, tipo, camada, largura, [x1, y1, x2, y2], A, A/mm², V, °C].
export const TROCO = { net: 0, tipo: 1, camada: 2, largura: 3, p: 4, a: 5 };

// O que a cor mostra. `minimo`: a escala nunca acaba abaixo disto, para uma placa folgada não ficar toda laranja.
export const GRANDEZAS = {
  corrente: { campo: 6, k: 1, unidade: "A/mm²", minimo: 5, nota: "corrente por secção da pista" },
  queda: { campo: 7, k: 1e3, unidade: "mV", minimo: 10, nota: "tensão perdida desde a fonte da net" },
  aquecimento: { campo: 8, k: 1, unidade: "°C", minimo: 5, nota: "acima da placa (IPC-2221)" },
};
const CORES = [[0, [107, 139, 214]], [0.35, [139, 92, 240]], [0.65, [224, 85, 154]], [1, [255, 122, 69]]];

export function cor(k) {
  k = Math.max(0, Math.min(1, k));
  let i = 1;
  while (k > CORES[i][0]) i++;
  const [a, ca] = CORES[i - 1], [b, cb] = CORES[i], f = (k - a) / (b - a);
  return ca.map((x, j) => Math.round(x + (cb[j] - x) * f));
}
export const css = (k) => `rgb(${cor(k).join(",")})`;

// O fim da escala: um número redondo logo acima do maior valor.
export function fimDaEscala(maior, minimo) {
  const x = Math.max(maior, minimo), p = 10 ** Math.floor(Math.log10(x));
  return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((m) => m * p).find((m) => m >= x * 0.9999);
}

export const amperes = (a) => (a >= 1 ? `${virgula(a, 2)} A` : a >= 0.01 ? `${virgula(a * 1e3, 0)} mA` : a >= 1e-4 ? `${virgula(a * 1e3, 1)} mA` : `${virgula(a * 1e6, 0)} µA`);
export const milivolts = (v) => (v >= 1 ? `${virgula(v, 2)} V` : v < 5e-5 ? "0 mV" : `${virgula(v * 1e3, v >= 0.01 ? 0 : 1)} mV`);

export const camadas = (dados) => [...new Set(dados.trocos.filter((t) => t[TROCO.tipo] === "pista").map((t) => t[TROCO.camada]))]
  .sort((a, b) => (a === "F.Cu" ? -1 : b === "F.Cu" ? 1 : a === "B.Cu" ? 1 : b === "B.Cu" ? -1 : a < b ? -1 : 1));
// Uma via conta em todas: atravessa a placa.
export const naCamada = (t, camada) => !camada || t[TROCO.tipo] === "via" || t[TROCO.camada] === camada;

const LINHAS = 10;
// As linhas da tabela, com a cor do pior pedaço de cada net na grandeza que se está a ver.
export function linhas(dados, grandeza, fim, escolhida) {
  const g = GRANDEZAS[grandeza], pior = dados.nets.map(() => 0);
  for (const t of dados.trocos) pior[t[0]] = Math.max(pior[t[0]], t[g.campo] * g.k);
  const vistas = dados.nets.map((n, i) => [n, i]).filter(([n], i) => i < LINHAS || n.net === escolhida);
  return vistas.map(([n, i]) =>
    `<tr data-net="${esc(n.net)}" tabindex="0" class="${n.net === escolhida ? "sel" : ""}" title="${esc(n.net)}: carrega para a ver sozinha"><td><i style="background:${n.j_a_mm2 == null ? "transparent" : css(pior[i] / fim)}"></i><span>${esc(n.nome)}</span></td>` +
    `<td>${amperes(n.i_a)}</td><td>${n.j_a_mm2 == null ? "plano" : virgula(n.j_a_mm2, casas(n.j_a_mm2))}</td><td>${milivolts(n.queda_v)}</td></tr>`).join("");
}

export function nota(dados) {
  const fora = dados.nets.length - LINHAS, quente = [...dados.nets].sort((a, b) => (b.dt_c || 0) - (a.dt_c || 0))[0];
  const partes = [];
  if (!dados.convergiu) partes.push("A solução do circuito não convergiu: estes valores podem estar errados.");
  if (quente) partes.push((quente.dt_c || 0) < 1 ? "Nenhuma pista ou via aquece mais de 1 °C acima da placa." : `A que mais aquece: ${quente.nome}, ${virgula(quente.dt_c, 1)} °C acima da placa.`);
  if (fora > 0) partes.push(`Mais ${fora} ${fora > 1 ? "nets levam" : "net leva"} menos corrente.`);
  partes.push("Dentro dos planos a corrente não se desenha.");
  return partes.join(" ");
}
