# Acabamento visual

| Detalhe | Evitar | Fazer |
|---|---|---|
| Raio concêntrico | O mesmo raio dentro e fora | Raio interior = raio exterior − padding (mínimo 0) |
| Bordas | Cor sólida (`#CFCFCF`), que salta à vista em fundos diferentes | Transparência: `1px solid rgb(0 0 0 / 0.12)`; em fundo escuro, branco com transparência |
| Cores | HSL, em que tons com a mesma luminosidade parecem mais claros ou escuros | OKLCH com luminosidade constante |
| Gradientes | Interpolação em sRGB, que pode dar cinzento a meio | `linear-gradient(in oklch, ...)`; confirmar os tons intermédios |
| Ícones | Traço fino ao lado de texto grosso | Traço ajustado ao peso da letra (por exemplo, 2.5 com negrito) |
| Carrosséis | Itens cortados a seco | Pontas esbatidas com `mask-image` |
| Modo escuro | Sombras pretas, que quase não se veem | Superfícies mais claras à medida que sobem |
| Safe areas | Conteúdo atrás do notch ou da barra de baixo | `env(safe-area-inset-*)` com `viewport-fit=cover` |
| Fotos com fundo branco | Caixas brancas à volta do produto | `mix-blend-mode: multiply` |

```css
.cartao { --raio: 40px; --espaco: 16px; border-radius: var(--raio); padding: var(--espaco); }
.cartao img { border-radius: max(0px, calc(var(--raio) - var(--espaco))); }

.carrossel { mask-image: linear-gradient(to right, transparent, #000 24px, #000 calc(100% - 24px), transparent); }

.barra { padding-bottom: max(16px, env(safe-area-inset-bottom)); }
```

## Cuidados

- `multiply` só serve em fundos claros. Também faz desaparecer texto e zonas brancas do próprio produto; nesses casos, usar uma imagem com fundo transparente.
- A máscara do carrossel não deve tapar o primeiro item no início nem o último no fim.
- OKLCH não garante contraste: medir sempre texto sobre fundo.
- Em SwiftUI com iOS 26 ou posterior, `ConcentricRectangle` alinha os cantos com o contentor. Confirmar a API na documentação da Apple e prever alternativa para versões anteriores.
