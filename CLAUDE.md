# CADX

Produto em desenvolvimento: editor DWG/DXF no navegador. Roda **local** (FastAPI + página, com DWG) e **web**
(https://araxaeletrica.com.br/cad/, estático na Hostinger, motor Python no navegador via Pyodide, só DXF).
Visão geral, uso, arquitetura e deploy: `README.md`.

Repositório: `C:\Users\darci.cidade\Claude-GIT\cadx` → https://github.com/DarciCJr/cadx (público). Push em `main`
publica o site (GitHub Actions + FTP). A pasta `Claude-ONE\cadx` do OneDrive guarda só documentos (validação);
o código vive no repositório.

## Regras do projeto

- Pasta de software: não segue o padrão `01_/02_/03_/04_` dos projetos de engenharia.
- Toda leitura/gravação de DWG passa por `backend/dwg_io.py`. Nada de conversor espalhado no código:
  a troca de conversor na ida para a web deve mexer só nesse arquivo.
- Salvar nunca sobrescreve o original: `<nome>_AAAAMMDD_HHMM.<ext>`.
- O cliente manda diff por handle; o servidor aplica sobre o documento aberto. Entidade não suportada
  deve ser preservada intacta, nunca regravada a partir do JSON da tela.
- O motor (`drawing.py`, `dwg_io.py`, `plot.py`, `webcore.py`) também roda no Pyodide: nada de dependência nativa
  nova nem de FastAPI fora de `app.py`. `webcore.py` espelha as rotas de `app.py`; mudou uma, mude a outra.
- Antes de concluir mudança: `python -m pytest tests -q` (o teste DWG só roda com o ODA File Converter instalado).
- Arquivos DWG de clientes não entram no repositório (dado de terceiros).
