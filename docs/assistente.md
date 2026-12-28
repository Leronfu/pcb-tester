# Assistente: a tua IA dentro da janela

O botão **Assistente**, na barra de cima, abre um painel de conversa ao lado da placa. A IA é escolha de quem usa a
app; por agora só está feita a ligação ao Claude (as outras estão em "Outras IAs"). Ela vê o projeto
aberto, os avisos, os periféricos e o fim da porta série, e usa as ferramentas do `pcbsim mcp`: medir, calcular
temperaturas, ler o `.pcb_sim`, ver os pinos no firmware.

A simulação não depende dele. Sem nenhuma IA instalada, o painel diz o que falta e o resto da app funciona. Os
números e o passa/falha vêm sempre da NeoSim.

## Como funciona

```
painel (assistente.js) → /assistente/enviar → assistente.py → motor (ia_claude.py) → claude -p → pcbsim mcp
```

- A NeoSim arranca o **Claude Code que já está instalado** no Mac, tal como a Anthropic o publica. Procura-o em
  `PCBSIM_CLAUDE`, no `PATH`, em `~/.local/bin`, `/opt/homebrew/bin` e `/usr/local/bin`. Versão mínima: 2.1.259.
- Cada mensagem é um processo `claude -p` com a saída em JSON por linhas; `--resume` continua a mesma conversa.
- A pasta de trabalho é `~/.pcbsim/assistente/`, vazia, e nunca a da placa.
- Com cada mensagem vai um resumo do estado da janela (`resumo_do_estado`, até 12 000 caracteres).
- Se o `.pcb_sim` aberto estiver na pasta do KiCad ou do firmware, o resumo diz que é só de leitura (`so_leitura`) e a
  IA propõe uma cópia no espaço de trabalho. Se mesmo assim tentar gravar lá, o painel não pede autorização
  (`servidor_mcp.recusa_certa`): diz porque não dá, e a IA fica a sabê-lo na mensagem seguinte.

## O que a IA pode fazer

| | |
|---|---|
| Terminal, ficheiros, internet | Não tem (`--tools ""`, `--restricted`) |
| Outros servidores MCP e ganchos do utilizador | Não se carregam (`--strict-mcp-config`, `--restricted`) |
| Ferramentas do pcbsim que só leem ou calculam | Correm sem perguntar (`SEM_PERGUNTAR`) |
| Gravar o `.pcb_sim`, os cenários, uma ficha ou um modelo 3D, compilar e correr o firmware, ler uma datasheet (pode descarregá-la) | Recusado até se carregar em **Autorizar nesta resposta** |
| Pastas do KiCad e do firmware | Só leitura, mesmo com autorização: o servidor MCP recusa escrever lá |

A autorização é por ferramenta e vale para uma resposta. O painel mostra os argumentos pedidos; a IA pode repetir
o pedido com outros argumentos dentro dessa resposta. Uma ferramenta nova do servidor MCP pede autorização até alguém
a pôr em `SEM_PERGUNTAR`.

## Claude: conta e regras da Anthropic

Fonte: <https://code.claude.com/docs/en/legal-and-compliance>, lida a 28 dez 2026.

- A sessão inicia-se no próprio Claude Code (`claude auth login`, que o painel abre no Terminal). A NeoSim não pede,
  não lê nem guarda credenciais, e não tem nenhum "entrar com o Claude" seu.
- O uso conta para os limites da subscrição de quem iniciou a sessão. Se o Claude Code estiver a
  usar uma chave da API (no ambiente, ou de um início de sessão com a consola), cada mensagem é paga à parte. O painel
  avisa e tem um botão para entrar com a subscrição.
- O programa não pode ser modificado nem perder nenhuma forma de autenticação.
- Pode dizer-se que a app corre o Claude Code, mas "Claude" não pode dar nome a uma função nem ao logótipo. Por isso o
  painel se chama Assistente.

**Antes de distribuir a NeoSim a outras pessoas**, é preciso aceitar os termos comerciais da Anthropic para correr o
Claude Code num produto, e cada pessoa entra com a conta dela. A mesma página diz que quem desenvolve produtos deve usar
uma chave da API; se houver dúvida, perguntar à Anthropic antes.

## Outras IAs

As ferramentas da NeoSim já são MCP, por isso cada IA entra com um motor novo (interface no cabeçalho do
`assistente.py`) e a escolha aparece no painel quando houver mais do que uma. Lido nas páginas oficiais a 28 dez 2026;
nenhuma destas está feita nem experimentada.

| IA | Como entraria | Conta da pessoa | Por confirmar |
|---|---|---|---|
| ChatGPT | [Codex app-server](https://learn.chatgpt.com/docs/app-server), feito para integrar noutros produtos | A OpenAI deixa usar os planos Go, Plus, Pro e Business [em apps que adiram](https://help.openai.com/articles/20001542) | Pedido de um client ID; como tirar o terminal ao Codex |
| Gemini | [Antigravity CLI](https://antigravity.google/terms), que substituiu o Gemini CLI nos planos pessoais | Os termos (secção 6) permitem pôr uma interface de terceiros por cima do programa sem alterações, e proíbem usar as credenciais fora dele | Como tirar o terminal e os ficheiros à CLI |
| Modelo local | [LM Studio](https://lmstudio.ai/docs/developer/openai-compat/tools) ou outro servidor compatível com a API da OpenAI | Não há conta, e os dados da placa não saem do computador | Que modelos usam bem as ferramentas |
| Qualquer uma com chave da API | A API do fornecedor, com o mesmo motor do modelo local quando for compatível | Paga à parte, na conta de quem tem a chave | Preços |

Regras para qualquer motor: só as ferramentas do pcbsim, autorização para o que grava, o programa oficial sem
alterações, o início de sessão do próprio fornecedor, e chaves da API só no Porta-chaves do Mac (nunca no `.pcb_sim`, no
`~/.pcbsim` nem no git).
