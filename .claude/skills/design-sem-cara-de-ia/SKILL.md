---
name: design-sem-cara-de-ia
description: "Usar ao criar, melhorar ou rever qualquer interface (site, landing page, app web ou móvel, dashboard, formulário, componente, animação), para o resultado não parecer gerado por IA. Aplica regras de acabamento visual, leis de UX, animação e rapidez percebida, e faz revisões com lista de problemas e correções. Ativar com pedidos como 'faz uma página', 'melhora este design', 'revê esta UI', 'parece feito por IA', 'parece vibe coded', 'anima isto' ou 'a app parece lenta'."
---

# Design sem cara de IA

Dois modos: **criar** (desenhar ou alterar uma interface) e **rever** (avaliar uma que já existe). Se o pedido for só uma opinião ou revisão, não alterar ficheiros.

## Prioridades

Quando duas regras chocam, ganha a que vem primeiro:

1. O que o utilizador pediu e a marca ou design system do projeto.
2. Acessibilidade e honestidade.
3. Clareza e facilidade de uso.
4. Acabamento visual e animação.

Os sinais de IA são indícios, não proibições. Se a marca é roxa ou usa Instrument Serif, manter. O problema é a escolha por omissão, sem razão.

## Criar

1. **Ver o que existe.** Ler tokens, componentes, tipos de letra e textos do projeto antes de inventar outros.
2. **Escolher uma direção.** Definir numa frase o público, a ação principal do ecrã e o carácter visual. Escolher uma referência adequada (tabela abaixo) e aproveitar os princípios, nunca a marca, os textos ou as imagens.
3. **Desenhar a estrutura** com as leis de UX: [references/leis-ux.md](references/leis-ux.md).
4. **Aplicar o acabamento**: [references/acabamento.md](references/acabamento.md).
5. **Tratar do movimento e da espera**: [references/animacao-e-rapidez.md](references/animacao-e-rapidez.md). Ler só se houver interação, carregamento ou animação.
6. **Passar o filtro anti-IA**: [references/sinais-de-ia.md](references/sinais-de-ia.md). Corrigir o que aparecer sem justificação.
7. **Verificar no ecrã**, se houver browser ou simulador: telemóvel e computador, modo claro e escuro se existirem, teclado, estados vazio, de erro e a carregar. Dizer o que não foi possível verificar.

| Para | Referência |
|---|---|
| Animações | Apple |
| Onboarding | Duolingo |
| UI de produto | Linear |
| Tipografia | Pentagram |
| Pesquisa e filtros | Airbnb |
| Direção de arte | Aesop |
| Dashboards | Notion |
| Landing pages | Stripe |
| Microinterações | Framer |

## Rever

1. Ver a interface a funcionar, se possível, e ler o código. Se só houver uma das duas coisas, dizê-lo.
2. Percorrer as quatro referências. Relatar apenas problemas observados, não a lista toda.
3. Ordenar por impacto:
   - **Grave**: impede ou engana (texto ilegível, botão tapado, dados inventados, erro sem saída).
   - **Médio**: atrapalha ou atrasa (hierarquia confusa, falta de resposta ao toque).
   - **Leve**: acabamento.
4. Para cada problema, indicar onde está, o que se passa e a correção concreta, com ficheiro e linha ou código quando houver.
5. Terminar com as três correções que mais mudam o resultado. Se estiver bom, dizer que está bom.

Formato:

| Gravidade | Onde | Problema | Correção |
|---|---|---|---|

## Limites

- Nunca inventar estatísticas, testemunhos, clientes ou estados como "todos os sistemas ativos". Sem dados reais, pedir ou deixar um marcador bem visível.
- Nunca simular progresso ou tempo restante que a app não conhece.
- Usar opções pré-escolhidas e "falta pouco" a favor da pessoa, nunca para vender extras ou esconder custos.
- Respeitar `prefers-reduced-motion` e manter contraste, foco visível e etiquetas nos campos.
