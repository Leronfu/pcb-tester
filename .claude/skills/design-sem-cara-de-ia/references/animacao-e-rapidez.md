# Animação e rapidez percebida

## Primeiro decidir se anima
Quanto mais vezes por dia se usa, menos deve animar. Um menu de comandos aberto por atalho deve ser instantâneo. Cada animação tem de explicar algo: de onde veio, para onde foi, o que mudou.

## Técnicas

| Situação | Fazer |
|---|---|
| Entrada de diálogos | Começar em `scale: 0.97` e `opacity: 0`, não em 0 |
| Botão ao toque | `:active { scale: 0.97 }` com cerca de 150 ms `ease-out` |
| Erro num campo | Abanar o campo e mostrar a mensagem, não só pintar a borda |
| Passos de um processo | Deslizar na direção do avanço, em vez de fade |
| Acordeão | `interpolate-size: allow-keywords` com transição de `height` |
| Troca de ícone | Desfoque curto (`blur(2px)`, cerca de 200 ms) |
| Mover elementos | `transform`, não `top`, `left` ou `width` |
| Trocar de tema | Desligar as transições durante a troca |
| Tooltips | Atraso no primeiro, nenhum nos seguintes |
| Gestos | `spring` que herda a velocidade do dedo |
| Arrastar para lá do limite | Resistência elástica e regresso |

`interpolate-size` não existe em todos os browsers: sem suporte, o acordeão deve abrir na mesma, sem animar. Alternativa: animar `grid-template-rows` de `0fr` para `1fr`.

```css
@media (prefers-reduced-motion: reduce) {
  *, ::before, ::after { animation-duration: .01ms !important; animation-iteration-count: 1 !important; transition-duration: .01ms !important; }
}
```

## Princípios clássicos aplicados à interface
- **Squash and stretch**: achatar no impacto para dar peso; pouco, e só em interfaces lúdicas.
- **Antecipação**: um pequeno recuo antes do movimento.
- **Staging**: guiar o olho para uma coisa de cada vez.
- **Pose to pose**: definir os estados inicial e final antes do meio.
- **Follow through**: partes que assentam depois de o corpo parar.
- **Slow in, slow out**: acelerar e desacelerar, sem velocidade constante.
- **Arcos**: trajetórias curvas quando o movimento é natural.
- **Ação secundária**: um pequeno detalhe que reforça a ação (visto ao guardar).
- **Timing**: curto e decidido.
- **Exagero**: só para tornar claro um momento, como um erro.
- **Volume**: perspetiva quando o objeto deve parecer real.
- **Apelo**: o conjunto deve ser agradável, sem distrair.

## Parecer mais rápido
1. Reagir ao toque em 0,1 s, mesmo que o trabalho demore ("A guardar").
2. Formatar enquanto se escreve.
3. Validar cada campo ao sair dele, antes do envio; limpar o erro mal seja corrigido.
4. Mostrar primeiro as ações principais e o resto em "Mais".
5. Ecrã esqueleto com a forma do conteúdo real, em vez de página branca.
6. Interface otimista em ações reversíveis: mostrar logo e, se falhar, repor e avisar. Nunca em pagamentos ou eliminações definitivas.
7. Mostrar o trabalho verdadeiro em curso ("28 de 40 companhias").
8. Pré-escolher a opção mais comum.
9. Em esperas longas, mostrar progresso e tempo restante, se forem conhecidos.
