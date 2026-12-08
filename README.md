# Manutenção de Final de Ano 2026 — Painel Executivo

Painel da parada de manutenção de final de ano da Goiás Verde (Luziânia), alimentado
automaticamente pelo board **Manutenção de Final de Ano 2026** do Monday.com.

## Como funciona

1. A equipe atualiza o board no Monday:
   - **Grupo** = linha da fábrica (Linha Atomatados, Linha Vegetais, Linha de Lata, Beneficiamento de Milho, Construção Civil)
   - **Elemento** = máquina
   - **Subelemento** = atividade (Status, Data, Nº OS, Executantes)
   - Elemento sem subelementos (ex.: Construção Civil) é tratado como uma atividade única
   - Comentários (atualizações) e mudanças de status viram o **histórico** de cada atividade no painel
2. A cada mudança no board, o Monday avisa (webhook) o Worker do Cloudflare
   `manutencao-monday-webhook`, que dispara o GitHub Actions (`.github/workflows/atualizar_manutencao.yml`).
   O workflow executa `parse_manutencao.py` e grava `data/manutencao.json`. Como segurança,
   ele também roda 1 vez por hora, das 06h às 20h.
3. O `index.html` (GitHub Pages) confere o JSON a cada 30 segundos. Uma mudança no Monday aparece no painel em cerca de 1 minuto.

## Modo TV

Para exibir na TV, abra o painel com `#tv` no final do endereço
(`https://geanfer10.github.io/Manutencao-Final-Ano/#tv`) e aperte F11.
O painel é montado em 1920×1080 e se ajusta exatamente à resolução da TV.

## Arquivos

| Arquivo | Função |
|---|---|
| `index.html` | Painel executivo |
| `data/manutencao.json` | Dados gerados automaticamente (não editar à mão) |
| `parse_manutencao.py` | Busca o board no Monday e monta o JSON |
| `.github/workflows/atualizar_manutencao.yml` | Agendamento da atualização |

## Configuração

- Secret do repositório: `MONDAY_API_TOKEN` (Settings → Secrets and variables → Actions)
- GitHub Pages: Settings → Pages → Branch `main`, pasta `/ (root)`
- Para atualizar na hora: Actions → *Atualizar dados da manutencao de final de ano* → **Run workflow**
