# Revisão de bugs do Kortes (31/12/2026)

Tudo desta lista, menos o item 1, foi corrigido na versão 1.0.26.

| Nº | O que acontecia | Como ficou |
|---|---|---|
| – | A exportação do editor falhava quando a página lia o progresso no mesmo instante em que o app gravava | corrigido |
| – | A exportação falhava com emoji ou símbolo (→) na legenda | corrigido |
| – | O editor não abria com certas letras ("Á", "Í") no usuário do Windows ou no título do vídeo | corrigido |
| 1 | A comparação final entre todos os momentos de um vídeo longo não acontece no app (modelo que não existe no nosso servidor, erro 404) | **mantido como está, por decisão do Kikito** (`rerank_llm` em `backend/src/config.py`) |
| 2 | O editor não seguia quem fala | segue, na prévia e na exportação, e o zoom vai por cima. Arrastar para o lado prende a imagem; "Seguir quem fala" volta |
| 3 | O editor perdia o título, a legenda e a "Tela dividida" do corte pronto | abre igual ao corte pronto; o título também pode ser editado ali |
| 4 | "Ajustar com IA" e "Aplicar a todos" descartavam a edição do editor | a edição vai junto. Corte juntado no editor é refeito a partir da própria edição |
| 5 | Trecho recusado pelo YouTube (403) levava a baixar o vídeo inteiro | tenta de novo com links novos antes disso |
| 6 | Falha no editor não aparecia no Painel | aparece em Painel → Problemas, "Editor falhou no PC do cliente" |
| 7 | Se uma parte do app caía, ele só pedia para reabrir | religa sozinho (até 5 vezes em 10 min) e avisa o Painel; só depois disso pede para reabrir |
| 8 | O que era exportado no editor não ia para a pasta de cortes | vai, como "NN - título (editado).mp4", ao lado do corte pronto |
| 9 | Título escrito à mão sumia se o vídeo foi feito com o título desligado | fica |
| 10 | Avisos em inglês no editor | em português |
| 11 | Arquivos baixados com nome técnico | "NN - título.mp4" |
| 12 | O registro do app crescia sem limite | cada arquivo tem no máximo 5 MB, mais um anterior |

Não coberto por esta revisão: lives, plano grátis e pagamento, instalação e atualização, e o PC do Francisco (o registro
dele não foi visto).
