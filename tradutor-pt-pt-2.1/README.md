# Tradutor PT-PT 2.1 — Performance Edition

Servidor MCP local de processamento documental. A versão 2.1 reduz trabalho repetido no fluxo de tradução sem alterar os critérios linguísticos herdados da versão 0.1.0 nem substituir os pacotes da versão 2.0 existentes no repositório.

## Arquitetura

- O modelo ligado ao MCP faz a tradução e a revisão bilingue.
- O servidor MCP local extrai e segmenta o documento, guarda o progresso e o glossário em SQLite, executa verificações e exporta ficheiros.
- A base de dados translator_jobs.sqlite3 fica na pasta de trabalho.
- O servidor só lê ficheiros dentro de TRANSLATOR_WORKSPACE, por defeito ~/TradutorPTPT.
- O servidor não chama uma API de tradução nem controla a concorrência das inferências do modelo. O SDK MCP está limitado à série 1.x porque o servidor usa FastMCP, removido na série 2.x.

## Fluxo MCP recomendado

1. Consultar list_supported_formats se o formato ou os limites forem desconhecidos.
2. Criar o trabalho com create_translation_job. Esta chamada extrai o documento e devolve o número de segmentos e os avisos.
3. Usar get_translation_batch uma vez para obter o primeiro lote.
4. Traduzir todos os segmentos do lote, mantendo os IDs, a ordem, a terminologia e as regras da versão 0.1.0.
5. Usar save_and_get_next_batch para guardar o lote e receber o próximo numa chamada MCP. Repetir até next_batch.segments estar vazio.
6. Consultar get_job_status, executar run_quality_checks e exportar com export_translation.
7. Usar save_translation_batch para integrações existentes, gravações de recuperação ou fluxos que não precisem de obter o lote seguinte.

A operação combinada pressupõe um único consumidor sequencial por trabalho. get_translation_batch não reserva segmentos; chamadas simultâneas podem devolver o mesmo lote. A versão 2.1 não paraleliza inferências do modelo.

inspect_document continua disponível para diagnóstico detalhado sem criar um trabalho. Evite chamá-la imediatamente antes de create_translation_job: ambas extraem o documento, pelo que essa sequência volta a fazer OCR e extração de formatos duas vezes.

## Otimizações da versão 2.1

- O fluxo normal evita a extração duplicada feita por inspect_document seguido de create_translation_job.
- save_and_get_next_batch combina a gravação atual com a leitura do próximo lote.
- A gravação é transacional e idempotente para reenvios com o mesmo texto.
- O contador de progresso avança pelo número de segmentos novos gravados, sem contar todas as linhas em cada lote.
- O tamanho máximo mantém-se em 100 segmentos. A configuração recomendada deve ser escolhida com o benchmark e validada quanto à qualidade.

Estas alterações reduzem trabalho local e chamadas MCP. Não eliminam o tempo de geração do modelo; o benchmark local não mede a inferência nem substitui uma medição integral no host MCP.

## Instalação

Requer Python 3.10 ou superior. Instale as dependências em requirements.txt e configure o host MCP para executar python server/server.py com o diretório de trabalho na raiz do pacote. A configuração stdio está em mcp.json e .mcp.json.

Em Windows, PDF digitalizado pode exigir Tesseract OCR e formatos DOC/PPT/XLS legados podem exigir LibreOffice.

## Testes e benchmark

Execute os testes de regressão com:

    python -m unittest discover -s tests -p "test_*.py"
    python tests/smoke_test.py

Execute o benchmark local com:

    python benchmarks/benchmark_pipeline.py

O benchmark usa documentos sintéticos e traduções determinísticas. Reporta extração, persistência, tempos locais e contagem de chamadas. Não contacta nem mede um modelo de tradução.

## Formatos e limitações

| Formato | Extração | Reconstrução no formato original |
|---|---|---|
| PDF pesquisável ou digitalizado | Sim; OCR opcional | PDF textual novo, sem preservar layout |
| DOCX, PPTX, XLSX | Sim | Sim, com limitações de formatação |
| CSV, TXT, Markdown, HTML | Sim | Sim |
| DOC, PPT, XLS | Via LibreOffice | Não; exportar DOCX/PDF |
| RTF, ODT, ODS, ODP, EPUB | Conforme dependências | Reconstrução integral ainda não implementada |

O OCR requer revisão. A extração não garante reconstrução visual. Não afirmar conclusão integral, preservação de layout ou equivalência semântica sem verificar o resultado.

## Execução manual

    python server/server.py

O processo comunica por MCP stdio; não escrever logs ou mensagens de diagnóstico em stdout.