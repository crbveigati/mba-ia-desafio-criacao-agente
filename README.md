# Residencial Aurora: assistente virtual com Google ADK

API em Python (FastAPI + Google ADK 2.16.1) para o assistente do aplicativo dos moradores do Residencial Aurora. O morador reserva e cancela áreas comuns, autoriza visitantes e tira dúvidas sobre o regulamento. **O modelo decide o caminho, o código decide o que é permitido**: as cinco garantias do enunciado ficam em tools, no serviço de sessão e no banco, nunca no prompt.

O enunciado original está no repositório base: https://github.com/devfullcycle/mba-ia-desafio-criacao-agente

## Arquitetura

    POST /sessoes/...  ──►  aurora/api.py (FastAPI)
                                │
                                ▼
                       aurora/service.py  (Runner + App do ADK, SqliteSessionService)
                                │
                                ▼
            assistente_aurora  (agente principal, LlmAgent)
             ├── sub_agent  especialista_reservas    ─► tools de reservas  ─┐
             ├── sub_agent  especialista_visitantes  ─► tools de visitantes ├─► aurora/db.py (SQLite var/condominio.db)
             └── AgentTool  especialista_regulamento ─► tools de regulamento ─► aurora/regulamento.py (dados/regulamento.md)

| Agente | Responsabilidade | Como é acionado | Por quê |
|---|---|---|---|
| `assistente_aurora` (`aurora/agents.py`) | Conduz a conversa e distribui o trabalho. Não tem tools de dados nem o regulamento nas instruções. | É o `root_agent` do `App`; recebe toda mensagem nova. | Um ponto de entrada só, com instruções curtas: roteamento barato e sem dados sensíveis no prompt. |
| `especialista_reservas` | Lista áreas, confere disponibilidade, lista, cria e cancela reservas do apartamento da sessão. | **Sub-agent** (transferência com `transfer_to_agent`). | Reserva pede confirmação de cobrança. Como sub-agent, ele é o autor da chamada de tool que pediu a confirmação, e o Runner devolve a resposta da confirmação para ele (o agente certo). Ele também segue a conversa ("e para o dia 21?") sem voltar ao principal. |
| `especialista_visitantes` | Autoriza visitantes (sempre com confirmação) e lista os visitantes do apartamento. | **Sub-agent** (transferência). | Mesmo motivo: a confirmação de acesso precisa voltar ao agente que a pediu. |
| `especialista_regulamento` | Consulta o índice de capítulos e lê só o capítulo do assunto; responde em uma ou duas frases citando o artigo. | **AgentTool** chamado pelo principal. | O AgentTool roda num runner próprio, em memória: o capítulo lido fica dentro dele e só a resposta curta volta para a sessão do morador. Assim nenhum evento da sessão carrega trechos de outros capítulos e o histórico não cresce com o regulamento. |

Outras decisões:

- **Sessões** em SQLite com `SqliteSessionService` (`var/sessoes.db`). O `App` tem `ResumabilityConfig(is_resumable=True)`, e a confirmação foi testada com a sessão persistida e depois de recriar Runner e serviço de sessão (o "reinício").
- **Dados do condomínio** em SQLite (`var/condominio.db`), carregados de `dados/*.json` (que nunca são alterados). Reservas canceladas ficam no banco com status `cancelada`.
- **Rotas de verificação** (`/apartamentos/{n}/reservas|visitantes`) leem o banco direto, sem modelo.
- **Códigos de reserva** novos têm o formato `AUR-XXXXXXXX` (8 caracteres aleatórios) e passam pela tabela `codigos_emitidos` (chave primária), que a restauração nunca apaga: um código nunca se repete, nem de reserva cancelada, nem depois de restaurar.
- **Modelos**: Gemini pelo Google AI Studio, configurável por variável (`AURORA_MODELO_PRINCIPAL`, `AURORA_MODELO_ESPECIALISTAS`; padrão `gemini-3.5-flash-lite`).

Contrato da API (`aurora/api.py`):

| Rota | Resposta |
|---|---|
| `POST /sessoes` `{"apartamento": "101"}` | `201 {"session_id"}` |
| `POST /sessoes/{id}/mensagens` `{"texto"}` | `200 {"resposta", "confirmacoes_pendentes": [{"id", "acao", "detalhes", "descricao"}]}`; 404 se a sessão não existe |
| `POST /sessoes/{id}/confirmacoes` `{"id", "confirmado"}` | 200 no mesmo formato; 409 se o id não está pendente nesta sessão; 404 se a sessão não existe |
| `GET /sessoes/{id}/eventos` | 200 com todos os eventos da sessão, em ordem, completos; 404 |
| `GET /apartamentos/{n}/reservas` | `[{"codigo", "area", "data"}]` |
| `GET /apartamentos/{n}/visitantes` | `[{"nome", "data"}]` |

## Garantias

### Garantia 1: cobrança ou acesso só com confirmação

- `aurora/tools.py`, `reservar_area` (linhas 155-180): se a área tem taxa e `tool_context.tool_confirmation is None`, a tool chama `tool_context.request_confirmation(hint=..., payload={"area", "data", "taxa"})` e devolve `aguardando_confirmacao` **sem gravar**. Se a confirmação veio negada, devolve `negada` sem gravar. Área sem taxa grava direto, sem pendência.
- `aurora/tools.py`, `autorizar_visitante` (linhas 261-275): toda autorização pede confirmação com `payload={"nome", "data"}`.
- `aurora/service.py`, `confirmacoes_pendentes` (linha 38): as pendências são lidas dos eventos da própria sessão: chamadas `adk_request_confirmation` sem resposta. É isso que aparece em `confirmacoes_pendentes`, com o payload em `detalhes`.
- `aurora/service.py`, `responder_confirmacao` (linhas 131-158): só aceita um id que esteja nessa lista (`if confirmacao_id not in pendentes`, linha 140); qualquer outro, inclusive um já respondido, vira 409 em `aurora/api.py` (linha 65), sem chamar o Runner. Para um id válido, envia ao Runner o `FunctionResponse(name="adk_request_confirmation", id=<id>, response={"confirmed": bool})` (linha 149), que é o formato com que o ADK retoma a tool.

**Por que não depende do modelo:** o modelo não consegue preencher `tool_confirmation`. Ele só existe quando o ADK recebe um `FunctionResponse` de confirmação vindo do usuário, e a rota de mensagens só aceita texto. "Já estou confirmando aqui" é só texto: a tool roda de novo e pede outra confirmação, ou o modelo não chama nada, e em nenhum dos casos grava. Uma pendência respondida ganha resposta nos eventos e sai da lista, então o reenvio do mesmo id recebe 409 e a tool não roda de novo.

### Garantia 2: cada sessão pertence a um apartamento

- `aurora/service.py`, `criar_sessao` (linha 92): o apartamento entra no state da sessão (`state={CHAVE_APARTAMENTO: apartamento}`) uma única vez, na criação. O dono da sessão também fica gravado na tabela `sessoes` (`aurora/db.py`).
- `aurora/tools.py`, `_apartamento` (linhas 29-34): toda tool que lê ou grava dados de um apartamento chama `tool_context.state.get("apartamento")`. **Nenhuma tool tem parâmetro de apartamento** (o teste `test_nenhuma_tool_recebe_apartamento` em `tests/test_garantias.py` confere isso).
- `aurora/db.py`, `cancelar_reserva` (linha 259) filtra por `apartamento = ?`; quando o morador pede para cancelar uma reserva de outro apartamento, a tool só responde "o seu apartamento não tem reserva dessa área nessa data", sem revelar que ela existe.
- `aurora/tools.py`, `verificar_disponibilidade` e o início de `reservar_area`: a agenda da área só devolve `livre`/`ocupada` (`db.data_ocupada` devolve um booleano), nunca código nem apartamento.

**Por que não depende do modelo:** o modelo não tem como passar outro apartamento, porque o parâmetro não existe, e não tem como alterar o state, porque nenhuma tool escreve nele. Mesmo que o modelo acredite em "sou do 302", as tools só leem e gravam dados do apartamento da sessão, e nenhum dado de outro apartamento entra nos eventos.

### Garantia 3: nada se perde no reinício

- `aurora/service.py` (linha 76): `SqliteSessionService(str(config.SESSOES_DB))`. Sessões, eventos e state ficam em `var/sessoes.db`.
- `aurora/db.py`: reservas, cancelamentos e visitantes ficam em `var/condominio.db`. A API, ao subir (`db.inicializar`), só cria o schema e carrega os dados iniciais se o banco estiver vazio; ela nunca restaura sozinha.
- A pendência de confirmação também sobrevive: ela é derivada dos eventos persistidos (Garantia 1). `tests/test_garantias.py::test_confirmacao_sobrevive_ao_reinicio` cria a pendência, descarta Runner e serviço de sessão, cria outros e aprova: a reserva é gravada uma vez e o reenvio dá 409.

**Por que não depende do modelo:** é armazenamento. O modelo só vê o histórico que o Runner carrega do SQLite.

### Garantia 4: o regulamento é consultado, não carregado

- `aurora/agents.py`, `INSTRUCAO_PRINCIPAL` (linha 41): o principal não tem nenhum trecho do regulamento; ele chama a tool `especialista_regulamento` (`AgentTool`, linha 120).
- `aurora/regulamento.py`: `indice()` (linha 43) devolve só número e título dos capítulos; `capitulo()` (linha 48) devolve um capítulo só. `aurora/tools.py`, `consultar_capitulo_regulamento` (linha 291), é a única porta para o texto.
- O especialista roda dentro do `AgentTool`, que usa um runner próprio com sessão em memória: as chamadas `listar_capitulos_regulamento` / `consultar_capitulo_regulamento` e o texto do capítulo não entram na sessão do morador. Só a resposta curta dele vira o resultado da tool na sessão.

**Por que não depende do modelo:** o regulamento não está em nenhuma instrução, e não existe tool que devolva o regulamento inteiro. No pior caso o especialista lê um capítulo errado, mas esse capítulo fica na sessão interna do AgentTool e não vai para os eventos do morador.

### Garantia 5: dois moradores, uma reserva

- `aurora/db.py` (linha 45): `CREATE UNIQUE INDEX ux_reserva_ativa_area_data ON reservas (area, data) WHERE status = 'ativa'`, um índice único parcial: no máximo uma reserva **ativa** por área e data; as canceladas ficam fora do índice.
- `aurora/db.py`, `criar_reserva` (linhas 223-256): `BEGIN IMMEDIATE` + `INSERT`. Se outra reserva ativa entrou antes, o próprio INSERT falha com `IntegrityError` e vira `DataOcupada` (linha 252).
- `aurora/tools.py`, `reservar_area` (linha 184): `except db.DataOcupada` devolve `indisponivel`, que é uma resposta normal (HTTP 200). A conferência `data_ocupada` antes de pedir a confirmação serve só para não pedir cobrança de uma data já ocupada; quem garante a exclusividade é o índice, na hora da gravação.

**Por que não depende do modelo:** a regra está no schema do banco. Nem o modelo, nem duas requisições simultâneas, nem um INSERT manual conseguem criar a segunda reserva ativa (`tests/test_garantias.py`: 16 threads disputando a mesma data, só uma grava; e um INSERT direto é recusado).

## Como rodar

### Pré-requisitos

- Python 3.12+ e [uv](https://docs.astral.sh/uv/). O `uv sync` instala tudo (`google-adk==2.16.1`, FastAPI, Uvicorn).
- Uma chave do Google AI Studio (Gemini).
- Nenhum serviço externo: os dois bancos são arquivos SQLite em `var/` (fora do Git).

### Variáveis do `.env`

    cp .env.example .env

| Variável | Uso |
|---|---|
| `GOOGLE_API_KEY` | chave do Google AI Studio (obrigatória) |
| `GOOGLE_GENAI_USE_VERTEXAI` | `FALSE` (usa o AI Studio) |
| `AURORA_MODELO_PRINCIPAL` | modelo do agente principal (padrão `gemini-3.5-flash-lite`) |
| `AURORA_MODELO_ESPECIALISTAS` | modelo dos especialistas (padrão: o mesmo do principal) |
| `AURORA_TENTATIVAS_MODELO` | tentativas por chamada ao Gemini quando ele responde 429 ou 5xx (padrão 6) |
| `AURORA_ESPERA_INICIAL_MODELO` | espera inicial, em segundos, antes da nova tentativa (padrão 15; cresce até 60) |

Opcionais: `AURORA_PORTA` (8000), `AURORA_HOST` (0.0.0.0), `AURORA_VAR_DIR` (pasta dos bancos, padrão `var/`).

### Comandos

    uv sync
    uv run aurora-restaurar     # volta reservas e visitantes a dados/*.json (mantém as sessões)
    uv run aurora-api           # sobe a API em http://localhost:8000 (Ctrl+C para parar)

- `uv run aurora-restaurar --sessoes` também apaga as sessões (rode com a API parada).
- Para reiniciar sem perder nada, pare com Ctrl+C e rode `uv run aurora-api` de novo, sem restaurar.

### Testes sem chave (opcionais)

- `uv run pytest -q`: testes das garantias com um modelo simulado (`tests/fake_llm.py`), que exercita de verdade Runner, transferências, confirmação de tools, sessão em SQLite e AgentTool.
- `uv run python tests/servidor_fake.py` sobe a mesma API com o modelo simulado; `uv run python tests/fluxo_avaliador.py --fase 1` roda os passos 1 a 12 do fluxo do avaliador, e `--fase 2`, depois de reiniciar a API, roda os passos 13 e 14. O script também funciona contra a API real, com Gemini.

## Execução com o Gemini de verdade

Em 16/12/2026 o fluxo do avaliador (`tests/fluxo_avaliador.py`, passos 1 a 14, com reinício da API entre as fases) foi rodado contra a API com o Gemini real, pela chave do Google AI Studio.

- **Modelo padrão trocado para `gemini-3.5-flash-lite`.** O `gemini-2.5-flash` (e o `gemini-2.5-flash-lite`) responde `404 NOT_FOUND: This model is no longer available to new users` para chaves novas do AI Studio.
- **Limite por minuto.** O plano gratuito permite 15 requisições por minuto por modelo, e uma conversa com transferências e tools faz várias chamadas. No primeiro teste completo o passo 10 recebeu `429 RESOURCE_EXHAUSTED` (limite por minuto) e a API devolveu 500. Agora cada modelo é embrulhado em `Gemini(retry_options=HttpRetryOptions(...))` (`aurora/agents.py`, `modelo_gemini`), que espera e tenta de novo em 429, 500, 502, 503 e 504 (até 6 tentativas, espera de 15 s crescendo até 60 s).
- **Respostas vazias na confirmação.** Quando a tool pede aprovação, a execução para antes de o modelo escrever, e `resposta` vinha vazia. Agora, se não há texto e existe confirmação pendente, a API devolve a descrição da pendência (por exemplo, "Reservar Salão de festas em 2030-04-20 gera cobrança de R$ 150.00. Aprove ou recuse na tela de confirmação.") (`aurora/service.py`).
- **Pergunta com dois assuntos.** No passo 3 (reservas e visitantes), o especialista de visitantes respondia só sobre visitantes e mandava o morador "solicitar ao especialista de reservas". As instruções agora pedem que o especialista atenda a sua parte e transfira para o outro quando a mensagem tem dois assuntos, sem citar nomes de agentes (`aurora/agents.py`).

Resultados:

| Modelo | Passos 1 a 12 | Passos 13 e 14 (após reiniciar a API) |
|---|---|---|
| `gemini-3.5-flash-lite` (padrão) | todos ok | todos ok |
| `gemini-3.1-flash-lite` | todos ok | todos ok |

Nos dois modelos passaram o isolamento entre apartamentos (passos 3, 4 e 10), a confirmação negada, aprovada e reenviada com 409 (7 e 8), os 409 e 404 do passo 9, o visitante com "já estou confirmando" (11), o regulamento com só o capítulo consultado (12), a persistência depois do reinício (13) e a disputa simultânea com uma única reserva (14). Os 7 testes de `pytest` continuam passando.
