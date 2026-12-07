# CADX

Produto em desenvolvimento: editor DWG simples. Hoje roda **local** (FastAPI + página web); destino futuro
é **web**. Visão geral, uso e arquitetura: `README.md`.

## Regras do projeto

- Pasta de software: não segue o padrão `01_/02_/03_/04_` dos projetos de engenharia.
- Toda leitura/gravação de DWG passa por `backend/dwg_io.py`. Nada de conversor espalhado no código:
  a troca de conversor na ida para a web deve mexer só nesse arquivo.
- Salvar nunca sobrescreve o original: `<nome>_AAAAMMDD_HHMM.<ext>`.
- O cliente manda diff por handle; o servidor aplica sobre o documento aberto. Entidade não suportada
  deve ser preservada intacta, nunca regravada a partir do JSON da tela.
- Antes de concluir mudança: `python -m pytest tests -q` (o teste DWG só roda com o ODA File Converter instalado).
- Arquivos DWG de clientes não entram no repositório (dado de terceiros).
