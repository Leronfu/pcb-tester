// Abas por cima da vista da placa: Placa · Energia · Cobre · Calor · Firmware · Testes.
//
// Cada aba regista-se com `registarAba({ id, nome, icone, pagina, abrir, fechar })`:
//   id      um dos de ORDEM (é ela que manda na posição, não a ordem do registo)
//   icone   o desenho do SVG (24 × 24, traço 2, sem o <svg>; regras em icones/LEIA-ME.md)
//   pagina  true: a aba ocupa a vista toda (um <section class="Pagina" id="aba-<id>"> dentro de #view)
//           e a placa em 3D fica em miniatura; false: a aba pinta por cima da placa
//   abrir   chamada ao entrar na aba; fechar, ao sair (parar os pedidos repetidos, repor as cores)
// `contaAba(id, n)` põe um número ao lado do nome (0 ou null tira-o).

const ORDEM = ["placa", "energia", "cobre", "calor", "firmware", "testes"];
const abas = new Map();
let atual = null;
let aoMudar = () => {};

const faixa = () => document.getElementById("abas-lista");
const botao = (id) => document.getElementById(`aba-botao-${id}`);

export const abaAtual = () => atual;
export const emPagina = () => !!(atual && abas.get(atual).pagina);
export function quandoMudar(f) { aoMudar = f; }

export function registarAba(aba) {
  if (!ORDEM.includes(aba.id)) throw new Error(`aba desconhecida: ${aba.id}`);
  abas.set(aba.id, aba);
  const b = document.createElement("button");
  b.className = "Aba";
  b.id = `aba-botao-${aba.id}`;
  b.type = "button";
  b.title = aba.dica || aba.nome;
  b.setAttribute("role", "tab");
  b.setAttribute("aria-selected", "false");
  b.setAttribute("aria-controls", aba.pagina ? `aba-${aba.id}` : "view");
  b.tabIndex = -1;
  b.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${aba.icone}</svg><span class="Nome"></span><span class="Conta" hidden></span>`;
  b.querySelector(".Nome").textContent = aba.nome;
  b.addEventListener("click", () => mostrarAba(aba.id));
  const seguinte = ORDEM.slice(ORDEM.indexOf(aba.id) + 1).map(botao).find(Boolean);
  faixa().insertBefore(b, seguinte || null);
}

export function contaAba(id, n) {
  const c = botao(id) && botao(id).querySelector(".Conta");
  if (!c) return;
  c.hidden = !n;
  c.textContent = n || "";
}

export function mostrarAba(id) {
  if (!abas.has(id)) id = "placa";
  if (id === atual) return;
  const antes = abas.get(atual), nova = abas.get(id);
  if (antes && antes.fechar) antes.fechar();
  atual = id;
  for (const [k, a] of abas) {
    const b = botao(k), sim = k === id;
    b.classList.toggle("Sel", sim);
    b.setAttribute("aria-selected", String(sim));
    b.tabIndex = sim ? 0 : -1;
    if (a.pagina) document.getElementById(`aba-${k}`).hidden = !sim;
  }
  const view = document.getElementById("view");
  view.dataset.aba = id;
  view.classList.toggle("EmPagina", !!nova.pagina);
  sessionStorage.setItem("aba", id); // passa por um recarregar da página (a placa mudou no disco)
  aoMudar(id);
  if (nova.abrir) nova.abrir();
}

// Depois de todas registadas: a que estava aberta antes de a página se recarregar, ou a Placa.
export function comecarAbas() {
  faixa().addEventListener("keydown", (ev) => {
    const passo = { ArrowRight: 1, ArrowLeft: -1 }[ev.key];
    if (!passo) return;
    const ids = ORDEM.filter((x) => abas.has(x));
    const id = ids[(ids.indexOf(atual) + passo + ids.length) % ids.length];
    ev.preventDefault();
    mostrarAba(id);
    botao(id).focus();
  });
  mostrarAba(sessionStorage.getItem("aba") || "placa");
}
