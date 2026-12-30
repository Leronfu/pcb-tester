// Aba Testes: o resultado de POST /testar (testar_placa.py) em listas por estado. O que falhou primeiro,
// o que passou no fim, fechado e por área.

const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const maiuscula = (t) => t.slice(0, 1).toUpperCase() + t.slice(1);
const ponto = (t) => (/[.!?…]$/.test(t) ? t : `${t}.`);

const svg = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
export const ICONES = {
  falhou: svg('<circle cx="12" cy="12" r="9.5"/><path d="m8.5 8.5 7 7M15.5 8.5l-7 7"/>'),
  ver: svg('<circle cx="12" cy="12" r="9.5"/><path d="M12 7v6M12 16.5v.1"/>'),
  nao_testado: svg('<circle cx="12" cy="12" r="9.5" stroke-dasharray="3.4 2.6"/><path d="M8.5 12h7"/>'),
  info: svg('<circle cx="12" cy="12" r="9.5"/><path d="M12 11.5V17M12 7.5v.1"/>'),
  passou: svg('<path d="m5 12.5 4.5 4.5L19 7.5"/>'),
};
const TITULOS = { falhou: "Falhou", ver: "A ver", nao_testado: "Não testado", passou: "Passou" };
const CONTAS = { falhou: "falhou", ver: "a ver", nao_testado: "não testado", passou: "passou" };

export const contas = (d) => Object.keys(TITULOS).map((e) =>
  `<button type="button" class="${e}${d.contagem[e] ? "" : " zero"}" data-ir="${e}" ${d.contagem[e] ? "" : "disabled"}><b>${d.contagem[e]}</b><span>${CONTAS[e]}</span></button>`).join("");

function linha(p, i, escolhida) {
  const mais = [p.como && `<p>${esc(maiuscula(ponto(p.como)))}</p>`, p.falta && `<p><b>Para testar:</b> ${esc(ponto(p.falta))}</p>`].filter(Boolean).join("");
  return `<li class="${p.estado}"><button type="button" data-i="${i}" aria-expanded="${i === escolhida}">${ICONES[p.estado]}<span class="t">${esc(p.titulo)}</span><span class="m">${esc(maiuscula(p.motivo))}</span></button>` +
    (mais ? `<div class="Mais" ${i === escolhida ? "" : "hidden"}>${mais}</div>` : "") + "</li>";
}

// `abertas`: as áreas do "Passou" que estão abertas.
export function listas(d, escolhida, abertas) {
  let html = "";
  const provas = d.provas.map((p, i) => [p, i]);
  for (const e of ["falhou", "ver", "nao_testado"]) {
    const l = provas.filter(([p]) => p.estado === e);
    if (l.length) html += `<section class="${e}" id="ts-${e}"><h4>${TITULOS[e]}<span>${l.length}</span></h4><ul>${l.map(([p, i]) => linha(p, i, escolhida)).join("")}</ul></section>`;
  }
  const passou = provas.filter(([p]) => p.estado === "passou");
  if (passou.length) {
    html += `<section class="passou" id="ts-passou"><h4>${TITULOS.passou}<span>${passou.length}</span></h4>`;
    for (const [a, nome] of Object.entries(d.areas)) {
      const l = passou.filter(([p]) => p.area === a);
      if (l.length) html += `<details data-area="${esc(a)}" ${abertas.has(a) ? "open" : ""}><summary>${ICONES.passou}<span>${esc(nome)}</span><small>${l.length}</small></summary><ul>${l.map(([p, i]) => linha(p, i, escolhida)).join("")}</ul></details>`;
    }
    html += "</section>";
  }
  return html + (d.notas.length ? `<div class="Notas">${d.notas.map((n) => `<p>${esc(ponto(n))}</p>`).join("")}</div>` : "");
}

export function cenarios(c) {
  if (c.a_correr) return `A correr os cenários: ${c.feitos} de ${c.total}.`;
  if (c.erro) return maiuscula(ponto(c.erro));
  if (!c.nomes.length) return "";
  return `${c.nomes.length} ${c.nomes.length > 1 ? "cenários" : "cenário"} do firmware${c.quando ? `, corridos às ${c.quando}` : " por correr"}.`;
}

// Que peças assinalar na placa: as da linha escolhida ou, sem nenhuma, as que falharam, as que há a ver e as
// de uma verificação por fazer que seja só de poucas peças (os condensadores todos tapavam a placa).
export function assinaladas(d, escolhida) {
  if (escolhida != null && d.provas[escolhida]) return d.provas[escolhida].refs.slice(0, 16).map((ref) => ({ ref, estado: d.provas[escolhida].estado }));
  const por = new Map();
  for (const e of ["falhou", "ver", "nao_testado"])
    for (const p of d.provas) if (p.estado === e && (e !== "nao_testado" || p.refs.length <= 3)) for (const r of p.refs) if (!por.has(r)) por.set(r, e);
  return [...por].slice(0, 16).map(([ref, estado]) => ({ ref, estado }));
}
