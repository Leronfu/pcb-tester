// Aba Firmware: os pinos do MCU e o que ele precisa para correr (dados de POST /firmware, estado_firmware.py).

const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const virgula = (x, c) => x.toFixed(c).replace(".", ",");

function nivel(p) {
  if (p.nivel === "pwm") return `<span class="Nivel pwm" title="${virgula(p.hz, 0)} Hz">${virgula(p.duty * 100, 0)} %</span>`;
  if (p.nivel == null) return '<span class="Nivel solto" title="Ninguém segura este pino: o que o firmware lê fica ao acaso">solto</span>';
  return `<span class="Nivel n${p.nivel}">${p.nivel}</span>`;
}

function tensao(p) {
  if (p.tensao != null) return `${virgula(p.tensao, 2)} V`;
  return p.pull === 1 ? "pull-up" : p.pull === -1 ? "pull-down" : "—";
}

function naPlaca(p) {
  if (!p.ligado) return '<span class="Mau">sem ligação na placa</span>';
  if (p.na_placa.length) return p.na_placa.map((x) => `<button type="button" data-ref="${esc(x.ref)}">${esc(x.texto.split(" · ").join(", "))}</button>`).join("");
  return p.refs.map((r) => `<button type="button" data-ref="${esc(r)}">${esc(r)}</button>`).join("");
}

export function pinos(d) {
  return d.pinos.map((p) => {
    const codigo = p.sem_modelo ? `${p.sem_modelo}, não se simula` : p.codigo.length ? p.codigo.join(", ") : d.com_codigo ? "não encontrado" : p.saida ? "saída" : "entrada";
    return `<tr><td>${esc(p.nome)}</td><td class="${p.codigo.length || !d.com_codigo ? "" : "Fraco"}" title="${esc(p.onde.join("\n"))}">${esc(codigo)}</td><td>${nivel(p)}</td><td>${tensao(p)}</td><td class="Pecas">${naPlaca(p)}</td></tr>`;
  }).join("");
}

export function nota(d) {
  const n = [], arranque = d.pinos.filter((p) => p.arranque && p.codigo.length).map((p) => p.nome);
  if (arranque.length) n.push(`${arranque.join(" e ")} também ${arranque.length > 1 ? "decidem" : "decide"} o modo de arranque.`);
  if (d.por_resolver) n.push(`Há ${d.por_resolver} ${d.por_resolver > 1 ? "usos de pinos" : "uso de um pino"} no código que não se ${d.por_resolver > 1 ? "conseguiram" : "conseguiu"} ler.`);
  if (!d.com_codigo && d.mcu) n.push("Sem a pasta do código, não se sabe o que o firmware faz com cada pino.");
  return n.join(" ");
}

const CERTO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label="Certo"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
const ERRADO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" role="img" aria-label="Falha"><path d="M6 6l12 12M18 6 6 18"/></svg>';
export const provas = (d) => d.provas.map((p) => `<li class="${p.ok ? "ok" : "mau"}">${p.ok ? CERTO : ERRADO}<span>${esc(p.nome)}</span><small>${esc(p.valor)}</small></li>`).join("");
