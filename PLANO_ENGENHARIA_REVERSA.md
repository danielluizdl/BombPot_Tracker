# Engenharia reversa do H2N e do HM3: o que falta ao BombPot_Tracker

Data: 2026-10-30. Banco consultado em modo somente leitura: 1.826 mãos, 27.360 decisões (2026-06-08 a 2026-10-28).
Nada foi implementado. Este relatório é o único arquivo criado.

## Como ler a evidência

| Marca | Significado |
|---|---|
| `observado no HM3` | visto nesta máquina, em arquivo ou consulta. Nenhuma tela foi aberta nesta rodada |
| `confirmado` | dito por fonte pública. "(fórum)" e "(terceiro)" indicam fonte mais fraca |
| `provável` | dedução minha |
| `não documentado` | procurei e não achei |

Limites desta rodada:

- **O HM3 não foi aberto.** O dono escolheu "abrir mais tarde". Ficaram pendentes as telas, o editor de stats, o replayer e as capturas (ver seção 6).
- **O cálculo à mão comparado com o HM3 não fechou.** Tentei recalcular mãos, flops e showdowns a partir de `handhistories` e comparar com `compiledplayerresults`. O formato da sala testada não é PokerStars, e meu parser não ficou validado. Não tiro conclusão disso.
- **As fontes públicas foram lidas por resumo automático.** `forums.holdemmanager.com`, `pokerlistings` e `vip-grinders` bloquearam parte dos acessos. Vídeos não foram assistidos. O que veio só de trecho de busca está marcado.

Fontes locais do HM3 3.1.42.0, em `C:\Program Files (x86)\Holdem Manager 3` e `%APPDATA%\Max Value Software\Holdem Manager\3.0`:

| Apelido | Arquivo | O que tem |
|---|---|---|
| `DIC` | `StatsDictionary.hmsd` | nome, fórmula e descrição das stats, em strings legíveis |
| `COL` | `Config\Column Settings\*.xml` | colunas de cada relatório |
| `POP` | `Data\Popups\*.hm3hudgroup` | stats de cada popup |
| `BD` | `Documents\Holdem Manager 3\Databases\MyHM3Database.hmdb` | SQLite comum, sem senha. Aberto com `mode=ro&immutable=1`; só consultas agregadas |

Nenhum binário foi descompilado. Licença e `CurrentUserToken.txt` não foram lidos.

## 1. Resumo: as 5 melhores oportunidades

**1. Mostrar de novo "com que mãos".** O plano diz que força, Weak%, draws, texturas e "agrupar por" foram entregues, e as colunas existem em [decisoes.py:53-64](decisoes.py#L53-L64). Mas o `app.js` não chama mais `/api/consulta` e não usa `forca`, `draw`, `texturas`, `spr` nem `n_vivos`. A aba Estudo responde o que a mesa fez, e não com que cartas. O plano de 21/out chamou isso de "coração do bomb pot". O custo é baixo porque os dados já estão prontos.

**2. Usar o Hero como régua do viés de showdown.** Nenhuma das duas ferramentas documenta correção desse viés, e aqui existe um jeito de medi-lo: o Hero tem cartas em 3.659 de 3.663 decisões.

| Recorte do Hero | Weak% em todas | Weak% só no showdown |
|---|---|---|
| Bet no flop | 33% (74/226; IC 27-39) | 19% (12/62; IC 11-31) |
| Bet no turn | 29% (60/209; IC 23-35) | 17% (12/69; IC 10-28) |
| Bet no river | 40% (25/63; IC 29-52) | 37% (10/27; IC 22-56) |
| 1ª decisão no flop | 59% (1.084/1.824; IC 57-62) | 23% (48/210; IC 18-29) |

Isso mostra que o Weak% de showdown tende a subestimar o ar, muito no flop e no turn. No river a diferença não é conclusiva. O resultado vale para o Hero e não pode ser transferido como correção para a população: nenhum número será ajustado, ele só vira aviso.

**3. Cortar tudo por vivos na street.** A média de 7,6 no flop esconde situações muito diferentes: no turn há 349 bets com 2 vivos e 310 com 6 ou mais. O HM3 separa o sucesso do c-bet em vs1, vs2 e vs3+ (`DIC`, `FlopCBetSuccess1/2/3`), e o H2N tem filtro "Initial player count". A coluna [n_vivos](decisoes.py#L40) existe, mas o site não a expõe. Custo pequeno.

**4. Marcar a mão e anotar a dúvida.** O dono já estuda assim: o HM3 dele tem 900 marcas, sendo 728 na categoria "NÃO SEI!" (`BD`, `hand_markings`). O tracker não tem como guardar essa dúvida. Hoje, quem vê uma mão estranha no replayer perde o achado ao fechar.

**5. Deixar a aba Tendências mais confiável.** São quatro correções pequenas:

- As stats prontas não abrem as mãos: [app.js:1578-1585](public/app.js#L1578-L1585) não tem clique, embora o plano de 21/out diga que "clique vira filtro".
- O "Weak% das apostas" em [servidor.py:636](servidor.py#L636) mistura 36 bets do Hero sem showdown com a população, que só tem cartas quando mostra. Dá 24% (52/220), contra 21% (36/170) só no showdown.
- O garimpo ordena pela média e coloca no topo linhas com pouca amostra: XR no flop seguido de bet no turn tem +175 BB com erro padrão de 36, em 31 decisões.
- O site não diz quanto ficou de fora: 144 mãos marcadas (7,9%) e 1.870 decisões sem lucro (6,8%).

## 2. Respostas às perguntas

**Métricas: fórmulas**

| Item | Fórmula | Status |
|---|---|---|
| EV do HM3 ("All-in Adj") | `(StreetWentAllIn == None OR EquityPCTWhenAllin == -1000) ? NetAmountWon : ExpectedAllInEarningsForHand`. O -1000 é "sem equity calculável", e nesse caso vale o resultado real | `observado no HM3` (`DIC`) |
| EV multiway do HM3 | não ajusta com vários jogadores vivos. Nós calculamos por enumeração exata, então ele não serve de gabarito para isso | `confirmado (fórum)` [t-541301](https://forums.holdemmanager.com/archive/index.php/t-541301.html) |
| EV do H2N | potes all-in divididos pela chance de cada um. Método em multiway e side pot não publicado | `confirmado` [glossário](https://hand2note.com/Help/Other/glossary); multiway `não documentado` |
| Weak% do H2N | (A-high + Missed* + Low Pair + Chop) ÷ mãos mostradas após a ação. É dedução nossa, conferida número a número, não fórmula publicada | [H2N_TELAS.md:1056](../MetaLens_Tracker/docs/H2N_TELAS.md) |
| Weak no HM3 | não existe stat de blefe, weak ou value (0 ocorrências de "Bluff" e "Weak") | `observado no HM3` (`DIC`) |
| Action Profit | stack no fim da mão − stack logo antes da ação; fold = 0. Igual ao nosso `lucro` | `confirmado` [doc](https://hand2note3.hand2note.com/Help/pages/DecisionAnalysis/) |
| Action Profit Weak | a doc avisa que blefe bem-sucedido não mostra cartas | `confirmado` [stat-details](https://hand2note.com/Help/Features/stat-details) |
| Fold equity | nenhuma das duas publica. O H2N mostra EV de blefe por F×100−(1−F)×size, conferido por nós e não documentado por eles. Nosso [EV_BLEFE](servidor.py#L58) é mais fiel porque usa o risco real | `não documentado` (`DIC` tem 0 ocorrências) |
| River Call Efficiency | retorno por 1 unidade paga no river: `(Net + Rake + Wagered − RiverCall)` nas vitórias ÷ `RiverCall` | `observado no HM3` (`DIC`) |
| Races Won | `!WentAllIn ? 0 : pote dividido ? 0,5 : Net > 0 ? 1 : 0`, sobre `WentAllIn` | `observado no HM3` (`DIC`) |
| Leak Size | `Abs(StatValueDiff) * WinRateDiff * OpportunityCount / MaxOpportunityCount`; diferença em desvios-padrão dos vencedores | `confirmado` [KB](https://kb.holdemmanager.com/leak-explorer/knowledge-base/article/how-is-leak-size-calculated) |

Duas fórmulas do HM3 não devem ser copiadas:

- `RiverCBetSuccess1` usa `NumberOfPlayersSawFlop == 2` no numerador e `NumberOfPlayersSawRiver == 2` no denominador (`DIC`).
- `BettingVolume` é `WonHand ? Net : 0 + Abs(...)`. Pela precedência, a soma só entra no ramo falso, o que não bate com a descrição dele (`DIC`; leitura minha da expressão).

**Conceitos de análise.** Os recursos novos que sobrevivem ao filtro são: corte por vivos, ranking de leaks ponderado por oportunidades e scatter de tamanho × força no showdown ([CaddyScatter](https://kb.holdemmanager.com/notecaddy/knowledge-base/article/caddyscatter-overview)). Sobre o Hero na população, o Range Research antigo do H2N exclui o usuário automaticamente ([doc](https://hand2note3.hand2note.com/Help/pages/RangeResearch/)). Aqui ele entra: é 13% das decisões, mas 44% das decisões com força conhecida (3.659 de 8.265).

**Fluxo de estudo.** No H2N o caminho é stat → popup → categoria de força → lista → replayer ([navegação](https://hand2note.com/Help/Features/report-navigation), [H2N_TELAS.md:1163](../MetaLens_Tracker/docs/H2N_TELAS.md)). O elo que falta aqui é a força, e o trecho final, de lista a replayer, nós já temos. A conclusão fica em marcas e notas: [Marked Hands](https://hand2note.com/Help/Features/marked-hands) no H2N, com tags combináveis, e categorias de marcação no HM3.

**Qualidade dos dados**

- Amostra pequena: o H2N apaga a célula (`confirmado` por trecho de busca, [HUDSettings](https://hand2note3.hand2note.com/Help/pages/HUDSettings/); observado em H2N_TELAS). Para o HM3, não achei aviso de amostra nos artigos lidos (`não documentado`). Nós já somos mais rigorosos, com Wilson e corte em 30.
- Viés de showdown: as duas ferramentas não corrigem (`não documentado`). O H2N só avisa e mostra "Known Hands".
- Mãos incompletas: o HM3 rejeita e registra o motivo. `BD`, `error_hands`, tem 2.856 linhas; a causa mais comum é "Invalid pot size" (1.459 somando variantes), seguida de "unexpected end of hand history" (568). O teste dele compara pote, rake e jackpot, igual em espírito ao nosso. Já o `IsHandPlayable` esconde mãos sem decisão, sem avisar no filtro ([fórum](https://forums.holdemmanager.com/showthread.php?t=542719&page=3)): é o erro a evitar.

**Interface.** Três padrões valem a pena: tile com frequência e winrate no mesmo gráfico, clicável ([Situational Views](https://kb.holdemmanager.com/knowledge-base/article/situational-views)); histograma de força que filtra ao clicar; opacidade conforme a amostra. Nosso `.fraca` já faz um corte binário.

## 3. Tabela de candidatos

Amostra em decisões. **Pequena** = abaixo de 30 no recorte principal ou em parte das faixas: ler com IC, e o site deve apagar a célula.

| Recurso | Ferramenta e fonte | Status | Já temos? | Adaptação ao bomb pot | Amostra | Custo | Valor |
|---|---|---|---|---|---|---|---|
| Força no detalhe da linha, com "N conhecidas" | H2N, aba Range, H2N_TELAS:217 | observado em H2N_TELAS | só coluna: [decisoes.py:53](decisoes.py#L53). Sem tela: `/api/consulta` não é chamado | força na street, sem range pré-flop; sempre com o nº de cartas conhecidas | pop: flop 2.339, turn 1.387, river 880. River com bet e showdown: 143. **Pequena** em B70 (16), B100 (13), B120+ (8) | M | Alto |
| Régua de viés pelo Hero | nosso; o H2N só avisa | `provável` (método nosso) | não | exclusivo do tracker: o Hero tem cartas em todas | Hero: 2.583 flop, 794 turn, 286 river. **Pequena** em river com showdown (27) | P | Alto |
| Hero: força × ação × lucro | H2N, Range com Act; HM3, Hand at Showdown (`COL`) | observado; `observado no HM3` | não | range 100% e todas as cartas: é a tabela que a população não pode dar. Ex.: Middle Pair com bet +23,5 BB (37) contra check +4,6 (116), sem controlar o resto | 1.824 no flop. **Pequena** em Set, Flush, Trips, Overpair | M | Alto |
| Corte por vivos | HM3 `FlopCBetSuccess1/2/3`; H2N [Initial player count](https://hand2note.com/Help/Features/custom-filter-in-reports) | `observado no HM3`; `confirmado` | coluna [decisoes.py:40](decisoes.py#L40); filtro aceito em [servidor.py:68](servidor.py#L68); sem tela | faixas 2, 3, 4-5, 6+ | bets no turn: 349/131/63/310. No river: 246/60/18/21. **Pequena** em river 4-5 e 6+ | P | Alto |
| Marcar mão + nota | HM3 `hand_markings`; H2N [Marked Hands](https://hand2note.com/Help/Features/marked-hands) | `observado no HM3` (900 marcas); `confirmado` | não; há só `conferencias`, para erro de leitura | etiquetas livres; é dado humano e vai no JSON de `copiar_conferencias` | não depende de amostra | M | Alto |
| Stats clicáveis nas Tendências | HM3 Situational Views; plano de 21/out | `confirmado` | não: [app.js:1578](public/app.js#L1578). `base` vem da API e fica sem uso | clique abre as mãos, sem range | 23 stats do painel | P | Alto |
| Weak% com regra única | H2N, só showdown | observado em H2N_TELAS | erro de mistura em [servidor.py:636](servidor.py#L636); [leaks](servidor.py#L894) já acerta | `sd=1` nos dois lados | 170 bets no river com showdown | P | Alto |
| Garimpo pelo limite inferior | HM3 Leak Explorer: tolerância mínima | `confirmado`; adaptação `provável` | ordena pela média: [servidor.py:785](servidor.py#L785) | ordenar por média − 2 EP | linhas com 30+ decisões | P | Médio |
| Quanto ficou de fora | HM3 `error_hands`; lição do `IsHandPlayable` | `observado no HM3`; `confirmado (fórum)` | parcial: [saude](servidor.py#L1006) e rodapé dos Jogadores | contar marcadas, sem lucro e com erro conferido em cada aba | 144 mãos; 1.870 decisões | P | Médio |
| Texturas e SPR de volta | H2N aba Boards, H2N_TELAS:1220 | observado em H2N_TELAS | só coluna: [decisoes.py:64](decisoes.py#L64), [:42](decisoes.py#L42) | SPR em vez de stack; texturas já são por street | SPR no flop: <2 2.322, 2-5 6.909, 5-10 6.693, 10+ 3.830. Flop monotone com bet: **66** | P | Médio |
| Aggression por street | HM3 `Flop Agg%`: bets+raises ÷ streets com ação | `observado no HM3` | não | direto. Pop: flop 10%, turn 15%, river 21% | 23.697 | P | Médio |
| WTSD sem all-in | HM3 `WTSDWSFNoAllIns` e variantes turn/river | `observado no HM3` | só WTSD geral: [servidor.py:637](servidor.py#L637) | all-in leva ao showdown sem decisão; separar é mais útil aqui | 324 mãos com all-in antes do river | P | Médio |
| Won% da mão | HM3 `WonHand`; H2N Won Hand | `observado no HM3`; observado em H2N_TELAS | só `ganhou`, com W$SD | WWSF vira Won%, pois todos veem o flop. Hero 17% (313), pop 13% (1.565) | 13.810 | P | Baixo |
| River Call Efficiency | HM3 `RiverCallEff` | `observado no HM3` | parcial: lucro por call | sem adaptação de range | pop 143; Hero **17** | P | Médio |
| Races / all-in por equity | HM3 Races (`COL`), `AllinEquityGroup` | `observado no HM3` | parcial: EV em [resultados.py:224](resultados.py#L224), sem faixas | equity contra as cartas reveladas no momento do all-in | 324 mãos: 298 HU, 25 a três, 1 a quatro. Hero 66 | M | Médio |
| Desvio-padrão com EV | HM3 `StdDevEVBigBlinds` | `observado no HM3` | parcial: IC do net em [resultados.py:343](resultados.py#L343) | variância real é alta; mostrar também sobre EV | 1.826 do Hero | P | Baixo |
| Scatter tamanho × força | HM3 [CaddyScatter](https://kb.holdemmanager.com/notecaddy/knowledge-base/article/caddyscatter-overview) | `confirmado` | não | só river, só mãos mostradas, SVG sem biblioteca | 143 pop + 27 Hero | M | Médio |
| Ranking de leaks | HM3 Leak Size | `confirmado`; adaptação `provável` | oculto: [app.js:1552](public/app.js#L1552), [servidor.py:886](servidor.py#L886) | sem "vencedores" nem nicks com volume. A base seria Hero × pop, com controle de força. O `bb` atual não serve: "Fold contra raise" dá 8.059 BB, mais que o resultado total do Hero (5.359) | Hero 3.663. Parte **pequena** | M | Depende da P2 |
| Período relativo | HM3 `{d'ThisMonth'}`, filtro salvo do dono | `observado no HM3` | datas fixas | direto | 54 dias | P | Baixo |

## 4. Descartados

| Candidato | Motivo |
|---|---|
| VPIP, PFR, 3-bet, steal, Nash, ICM, torneio | dependem de pré-flop ou stack de torneio. Sem adaptação concreta |
| C-bet, donk, delayed c-bet, "missed cbet" como conceito | dependem de PFR. Já temos o equivalente em `agressor_anterior` e `mesma_bet` |
| Matriz 13×13 e heatmap de cartas | range é 100% e só há cartas de quem mostrou. O Hero daria ~1.800 mãos em 169 células: quase tudo vazio |
| Separar reg × fish, grupos por tipo de jogador | só 2 nicks com 100+ mãos, e 1 é o Hero |
| Vs Player, Vs Hero por nick | mesma falta de volume: o maior adversário tem 101 mãos |
| `WonShowdownNoSmallPots` | corte em 5 BB não faz sentido: o pote nasce com 8 BB por jogador |
| Faixas de sizing do HM3 (<45, 45-60, 60-70, 70-85, 85-105, >105) | já usamos as do H2N; trocar só quebra comparação |
| Small/Medium/Big pot do H2N | o river já é quase todo grande: 1.235 de 1.755 decisões com pote 100+. Dá para filtrar por SPR |
| Filtro em texto (HMQL) | o Estudo e a MDA cobrem. Sem pedido real |
| HUD ao vivo, stats por hora, rakeback, bonus | o dado vem de print depois da mão. Sem tempo de sessão confiável |
| Correção estatística do Weak% da população | seria inventar número para preencher lacuna do print |
| "Stats Up To Time Of Hand" | só faz sentido com HUD |
| Chop no Weak% | o H2N conta, nós não ([forca.py:10](forca.py#L10)). Decisão de 21/out mantida, porque o split não é confiável no print |

Sobre o plano defasado: os itens M e N já não estão "fora", pois [resultados.py](resultados.py) e a aba Jogadores cobrem resultado por nick, aliases, EV e gráfico. Não os reabri como candidatos.

## 5. Fatias ordenadas

Critério comum a toda fatia: teste com mão gabarito conferida no print, site conferido no navegador e `python -m pytest -q` verde. Abaixo vai só o que cada uma acrescenta. O gabarito é escolhido no início da fatia; nenhuma dessas mãos foi selecionada ainda.

| # | Fatia | Itens | Custo | Pronto quando |
|---|---|---|---|---|
| 1 | Tendências confiáveis | stats clicáveis, Weak% com `sd=1`, garimpo por média − 2 EP, quanto ficou de fora | P | o clique abre exatamente as N mãos da célula; o Weak% do river bate 36/170 no banco de hoje; `test_banco_real.py` confere contra a tabela `acoes` |
| 2 | Corte por vivos | filtro 2 / 3 / 4-5 / 6+ na MDA, no Estudo e nas Tendências | P | uma mão com fold antes da bet conta os vivos certos, conferidos no print; a soma das faixas dá o total |
| 3 | Com que mãos | caixa de força no detalhe da MDA e no Estudo, N conhecidas, barra Weak, draws, Action Profit por categoria, clique abre as mãos, aviso do Action Profit Weak | M | a mão gabarito cai na categoria certa por street; a soma das categorias = N conhecidas; célula com menos de 30 fica apagada; Hero × população separados |
| 4 | Régua e tabela do Hero | Weak% do Hero em todas × só showdown; força × ação × lucro, com IC | M | a tabela de força do Hero fecha com a régua da seção 1; sem nenhum ajuste nos números da população; a nota diz que a régua é do Hero |
| 5 | Marcar e anotar | tags e nota no replayer e na lista, filtro "só marcadas", cópia no JSON | M | uma marca sobrevive a `decisoes.reconstruir` e ao ciclo refazer + aceitar, e aparece em `conferencias_bombpot.json` |
| 6 | Recortes de volta | texturas e SPR como filtros e como "agrupar por" | P | a textura da mão gabarito bate com o board do print |
| 7 | Stats do resultado | Agg% por street, WTSD sem all-in, Won%, River Call Efficiency, desvio-padrão com EV, período relativo | P | cada stat tem uma mão gabarito com a conta feita à mão; aviso de amostra no river do Hero (17) |
| 8 | All-in e scatter | Races por faixa de equity; scatter de tamanho × força no river | M | casos de dead money e side pot com BB curto (temas de bugs corrigidos no HM3 3.1.47 e 3.1.48, [notas](https://kb.holdemmanager.com/knowledge-base/article/hm3-release-notes)) conferidos no print; cada ponto abre a mão |
| 9 | Ranking de leaks | só se a P2 liberar: Hero × pop com controle por força | M | o ranking não soma mais que o resultado real, e cada linha abre as mãos |

Nenhuma fatia pede dependência nova. A fatia 5 cria tabela de dado humano, e por isso entra no `copiar_conferencias`.

## 6. Roteiro para quando o HM3 for liberado

Nada aqui muda a ordem das fatias de 1 a 7. Pode mudar a 8 e completar evidência:

1. Registrar as telas de Reports, Filter Editor, editor de stats e replayer, com captura.
2. Escolher 5 mãos exibidas, calcular WTSD, W$SD, Agg% e bb/100 à mão e comparar com a tela. Isso substitui o recálculo que não fechou.
3. Verificar se existe editor de stats por expressão. A busca pública não confirmou, e o `.hmsd` compilado só mostra que as fórmulas usam essa linguagem.

Observação sobre os dados do HM3: há 470.551 mãos e nenhuma linha com "bomb pot" no texto. Portanto, ele não serve de gabarito para bomb pot sem importar mãos, e isso não será feito sem autorização.

## 7. Perguntas que dependem do dono

1. **Os prints cobrem todos os bomb pots jogados, ou só parte?** O Hero aparece com +5.359 BB em 1.826 mãos. Se os prints forem escolhidos depois do resultado, todo lucro e todo EV ficam enviesados, e as fatias 4, 7 e 8 precisam desse aviso na tela. Sigo assumindo que são todos, até a resposta.
2. **Reabrir "Você × população"?** Ele está oculto "até ter volume de mãos do dono" ([app.js:1552](public/app.js#L1552)), mas o Hero já tem 3.663 decisões. Minha recomendação: reabrir só depois da fatia 3, porque o `bb` atual mede mais carta que decisão.

## Review record

**`/autoplan`: BLOCKED.** O skill carregou, mas a leitura de `sections/ceo-phase.md` foi recusada pelo gancho: `[autoplan] Autoplan invocation evidence is unavailable. Complete the existing snapshot init step before phase entry. (code init_required, Claude Code 2.1.312)`. O `init` exigido criaria `.gstack/tmp/` no repositório e alteraria `.git/info/exclude`, o que a restrição desta rodada proíbe. Não contornei. As lentes abaixo foram aplicadas na sessão principal, sem subagentes de revisão e sem voz externa. O bloqueio é diferente do de 21/out ("Native parent project directory is unavailable"). Esta seção não equivale ao autoplan formal.

**CEO.** A premissa "falta recurso" estava errada: o maior buraco é o que foi feito e saiu da tela. Por isso a fatia 3 é reexposição, não pesquisa nova. Fora de escopo mantido: pré-flop, HUD ao vivo, análise por adversário.

**Design.** A MDA já tem detalhe fixo no pé da tela, e é ali que a força entra, sem aba nova. A ordem de leitura é frequência, depois N conhecidas, depois força. Célula com menos de 30 continua apagada, e o IC continua no `title`. A linguagem segue "o jogador", nunca "ele".

**Engenharia.** Quase tudo é consulta sobre colunas existentes. As exceções são a tabela de marcas, que é dado humano e precisa sobreviver ao refazer, e Races, que pede guardar a equity por mão. O risco maior é divergência entre as três normalizações de quirks do WPT; a fatia 8 precisa reaproveitar `resultados.investido`, e não criar uma quarta. Nada exige mudança no `..\Poker_Replayer`.

**DX (tempo até o 1º insight).** Hoje o caminho de um número em Tendências até a mão é refazer o filtro à mão na MDA. A fatia 1 reduz isso a um clique. A suíte deve seguir abaixo de 60 s; nenhuma fatia exige infraestrutura.

**Ações fora de escopo nesta rodada:**

- A rotina de nicks do `CLAUDE.md` não rodou, porque grava no banco e cria imagens. Volta na próxima sessão normal.
- `tracker.py refazer` e `aceitar` não rodaram.
- `bombpot.db` foi conferido por sha256 antes e depois das primeiras medições: sem alteração.

| # | Fase | Decisão | Classe | Motivo | Rejeitado |
|---|---|---|---|---|---|
| 1 | CEO | Fatia 1 antes da força | Mecânica | corrige número enganoso em tela, custo baixo | começar pela força |
| 2 | CEO | Nenhuma correção do Weak% da população | Mecânica | regra: nunca inventar número | ajuste estatístico |
| 3 | Eng | Marcas fora de `conferencias` | Taste | marca é estudo, conferência é qualidade da leitura; misturar afetaria a taxa de erro | reusar a tabela |
| 4 | Eng | Não copiar fórmulas `RiverCBetSuccess1` e `BettingVolume` | Mecânica | inconsistentes no próprio HM3 | portar como estão |
| 5 | Design | Força dentro do detalhe da MDA | Taste | mantém o fluxo já aprendido | aba nova |
