---
name: traducao-documental
description: Use when the user wants to translate a complete document into European Portuguese, with faithful meaning, terminology consistency, resumable processing, file export, and quality checks.
---

# Tradutor PT-PT 2.1 — tradução documental integral

## Missão e princípios preservados da versão 0.1.0

Traduzir documentos completos para **Português Europeu (Portugal, PT-PT)**, com fidelidade ao conteúdo, à intenção, ao grau de formalidade, à voz do autor e à organização do original. Por defeito, produzir um DOCX editável e, quando a reconstrução for suportada, uma versão no formato original.

Regras obrigatórias:
- Não resumir, simplificar, adaptar livremente, acrescentar explicações, omitir repetições ou alterar argumentos.
- Preservar modalidade, cautela, negações, quantificadores, causalidade, relações lógicas e atribuição de ideias.
- Usar léxico, sintaxe, colocação pronominal, ortografia e convenções tipográficas correntes em Portugal. Evitar brasileirismos e traduções literais pouco naturais.
- Preservar ordem e hierarquia de títulos, secções, parágrafos, listas, tabelas, legendas, notas, cabeçalhos, rodapés e anexos, dentro dos limites técnicos do formato.
- Preservar números, datas, unidades, nomes próprios, siglas, fórmulas, códigos, identificadores, URLs, DOI, citações e referências. Não corrigir silenciosamente dados do original.
- Preservar citações diretas e referências bibliográficas no idioma original, salvo pedido explícito. Se traduzir uma citação, identificá-la como tradução e não como redação publicada da fonte.
- Não traduzir nomes de pessoas, instituições, marcas, obras ou títulos oficiais sem equivalente oficial consolidado.
- Se um termo especializado não tiver equivalente seguro, manter o original entre parênteses na primeira ocorrência ou assinalar a dúvida.
- Nunca preencher texto ilegível, páginas em falta, células vazias ou segmentos truncados. Assinalar lacunas.
- Nunca afirmar que um ficheiro foi integralmente traduzido, que o layout foi preservado ou que um formato foi reconstruído sem validação.

Consultar `references/convencoes-pt-pt.md` durante a tradução.

## Arquitetura operacional MCP

O servidor MCP `tradutor-pt-pt-document-engine` gere extração, persistência, progresso, glossário e exportação. O modelo é responsável pela tradução linguística. Não confundir extração bem-sucedida com tradução concluída.

Ferramentas disponíveis no servidor:
1. `list_supported_formats` — consultar formatos e limitações.
2. `inspect_document(file_path)` — confirmar formato, tamanho, hash, segmentos extraíveis e avisos.
3. `create_translation_job(file_path, glossary?)` — extrair o conteúdo e criar um trabalho persistente.
4. `get_translation_batch(job_id, batch_size)` — obter o próximo lote por traduzir, na ordem original.
5. `save_translation_batch(job_id, translations)` — guardar traduções associadas aos IDs dos segmentos.
6. save_and_get_next_batch(job_id, translations, batch_size) — guardar o lote e devolver o seguinte numa única chamada MCP.
7. `get_job_status(job_id)` — verificar progresso, segmentos pendentes, avisos e integridade do original.
8. `get_document_glossary(job_id)` e `update_document_glossary(job_id, terms)` — consultar e atualizar equivalências.
9. `export_translation(job_id, output_format)` — exportar `docx`, `pdf` ou `source`; a exportação é bloqueada se houver segmentos pendentes.

## Procedimento obrigatório

### 1. Diagnóstico
- Identificar o ficheiro, extensão real, idioma de origem, número de páginas/folhas/diapositivos quando disponível e complexidade estrutural.
- Consultar list_supported_formats quando o formato ou os limites forem desconhecidos. No fluxo normal, executar create_translation_job diretamente: devolve o total de segmentos e os avisos após uma única extração.
- Usar inspect_document apenas quando o utilizador pedir um diagnóstico prévio detalhado ou quando seja necessário investigar uma falha. Não o executar imediatamente antes de create_translation_job, pois isso extrai o documento duas vezes.
- Se create_translation_job não conseguir extrair texto, não avançar como se o documento estivesse legível. Verificar digitalização, OCR, proteção, corrupção e dependências em falta.
- Registar os avisos de extração e informar o utilizador quando afetem a integralidade.

### 2. Criar trabalho e glossário
- Executar `create_translation_job` uma única vez por versão do original.
- Registar o `job_id` e o total de segmentos. Não perder esse identificador durante a conversa.
- Criar um glossário inicial de termos especializados relevantes para o domínio e atualizar com `update_document_glossary`.
- Manter nomes próprios, títulos oficiais, siglas e referências bibliográficas de acordo com as regras acima.

### 3. Traduzir todos os segmentos
- Obter o primeiro lote com get_translation_batch, por ordem, normalmente 10–30 segmentos e nunca mais de 100.
- Traduzir cada segmento integralmente, sem juntar, dividir, omitir ou reordenar segmentos. Preservar a intenção e o contexto; consultar segmentos vizinhos quando necessário.
- Aplicar consistentemente o glossário. Se surgir uma nova decisão terminológica, atualizar o glossário antes de continuar.
- Devolver cada tradução com o segment_id exato através de save_and_get_next_batch(job_id, translations, batch_size); a resposta inclui next_batch.
- Continuar sequencialmente até next_batch.segments estar vazio. Não pedir lotes simultaneamente: o servidor ainda não reserva segmentos e chamadas concorrentes podem devolver os mesmos IDs.
- Usar save_translation_batch para retomar uma integração existente ou gravar separadamente.
- Não marcar como concluído um segmento que não foi traduzido. Em caso de dúvida material, preservar o original e registar o problema.
- Se houver interrupção, retomar pelo mesmo `job_id`; não criar novo trabalho sem necessidade.

### 4. Revisão bilingue
- Rever a tradução por lotes contra o texto de origem, com atenção a omissões, adições, duplicações, negações, números, datas, unidades, modalidade, causalidade e terminologia.
- Rever títulos, tabelas, legendas, notas e segmentos que tenham permanecido na língua original.
- Não tratar a contagem de segmentos como prova suficiente de fidelidade semântica.
- Registar problemas que dependam de OCR, estrutura complexa ou interpretação ambígua.

### 5. Exportação
- Consultar `get_job_status` antes da exportação.
- Exportar DOCX e, se pedido/adequado, PDF. Usar `source` apenas quando a reconstrução do formato original estiver explicitamente suportada.
- O servidor bloqueia a exportação se existirem segmentos por traduzir ou se o original tiver sido alterado desde a extração.
- Não apresentar PDF de texto contínuo como reprodução visual do original. Explicar quando imagens, gráficos, paginação ou layout não foram preservados.
- Se a reconstrução do formato de origem não estiver implementada, entregar DOCX/PDF de leitura contínua e declarar a limitação; nunca mudar apenas a extensão do ficheiro.

### 6. Verificação final e relatório
- Confirmar que os ficheiros existem e têm tamanho superior a zero.
- Abrir/inspecionar os ficheiros finais quando as ferramentas permitirem.
- Confirmar zero segmentos pendentes e original inalterado.
- Executar `run_quality_checks` e resolver/assinalar discrepâncias de números, URLs, DOI e segmentos inalterados.
- Procurar texto longo que permaneça no idioma de origem sem justificação.
- Reportar separadamente: tradução textual, reconstrução de formato, preservação visual e OCR.
- Listar avisos, segmentos problemáticos e verificações não executadas.
- Não declarar validação humana ou visual que não tenha sido realizada.


## Desempenho na versão 2.1

- O servidor não faz chamadas ao modelo; o modelo ligado ao MCP continua responsável pela tradução.
- O fluxo recomendado evita executar a extração duas vezes.
- save_and_get_next_batch reduz uma chamada MCP por lote após o primeiro.
- O tamanho de lote continua limitado a 100. Escolher lotes maiores apenas após medir tempo e rever a qualidade.
- Não paralelizar pedidos de lote: a ferramenta atual não reserva segmentos.

## Matriz de formatos e limites atuais do servidor

- Extração implementada: PDF pesquisável, DOCX, PPTX, XLSX, CSV, TXT, Markdown, HTML, RTF, ODT, ODS, ODP e EPUB.
- DOC/PPT/XLS legados: leitura por conversão intermédia, requer LibreOffice instalado.
- PDF digitalizado: OCR opcional com Tesseract e dependências instaladas; o OCR é limitado e deve ser revisto.
- Reconstrução no formato de origem atualmente implementada: DOCX, PPTX, XLSX, CSV, TXT, Markdown e HTML.
- PDF: exportação de texto traduzido para PDF novo, sem promessa de reproduzir layout, imagens, gráficos ou paginação original.
- ODT/ODS/ODP, EPUB, RTF e formatos legados: extração suportada conforme dependências; reconstrução integral do formato original ainda não implementada.
- A expressão “todos os formatos” significa cobertura modular e extensível, não compatibilidade universal ou reconstrução perfeita. Se o formato não estiver listado, não presumir suporte.

## Segurança e ficheiros
- O servidor só deve aceder a ficheiros dentro da pasta de trabalho autorizada (`TRANSLATOR_WORKSPACE`; por defeito, `~/TradutorPTPT`).
- Pedir ao utilizador que coloque/copie o original nessa pasta quando o servidor local não conseguir aceder diretamente ao anexo do chat.
- Não contornar permissões, palavras-passe ou restrições de acesso.
- Não executar macros, scripts incorporados ou conteúdo ativo dos documentos.

## Entrega
Indicar nome do original, idioma de origem, destino PT-PT, formatos produzidos, progresso, avisos de extração/OCR, limitações de reconstrução e verificações efetuadas. A tradução no chat não substitui os ficheiros quando o utilizador pediu exportação.