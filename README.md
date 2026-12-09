# CADX — editor DWG/DXF no navegador

Abre um DWG/DXF no navegador, desenha e modifica no estilo CAD e salva em **DWG** (ou DXF), sempre como
cópia `<nome>_AAAAMMDD_HHMM`. Também plota PDF (model ou layout) e extrai atributos/blocos/textos/layers em CSV.

- **Editáveis por propriedade:** LINE, TEXT, MTEXT, CIRCLE, ARC, LWPOLYLINE do model space (e cotas novas).
- **Qualquer objeto do model** (blocos com atributos, hachuras, cotas, tabelas, elipses, splines…) pode ser
  movido, copiado, girado, escalado, espelhado, apagado e trocado de layer: a tela manda a operação e o
  servidor aplica no objeto original com o ezdxf, sem regravá-lo a partir da tela.

## Duas formas de usar

| | Versão web | Versão local |
|---|---|---|
| Onde | https://araxaeletrica.com.br/cad/ | `iniciar.bat` → http://127.0.0.1:8765 |
| Formato | **DXF** (abre e salva) | **DWG** e DXF (com o ODA File Converter) |
| Onde o desenho é processado | no próprio navegador: o arquivo **não é enviado** a servidor nenhum | no servidor Python do próprio PC |
| PDF / CSV | sim (PDF gerado no navegador) | sim |

As duas usam o **mesmo motor** (`backend/drawing.py` + ezdxf). Na web ele roda em Python dentro do navegador
(Pyodide, num Web Worker); a página detecta sozinha se há servidor local (`api/status`) e escolhe o modo.
Na primeira visita a versão web baixa ~15 MB (Python + bibliotecas) e leva alguns segundos para ficar pronta;
depois fica no cache do navegador.

DWG na web depende de um conversor licenciado para uso em serviço (ver *Caminho para DWG na web*).
Até lá: no AutoCAD, *Salvar como → DXF*, editar no CADX web e reabrir o DXF no AutoCAD.

## Rodar local

```
iniciar.bat            (ou: python -m uvicorn backend.app:app --port 8765)
```
Abrir http://127.0.0.1:8765

Dependências: `pip install --user -r requirements.txt`

## Conversor DWG (obrigatório para .dwg)

DWG é formato fechado da Autodesk. O CADX converte DWG ↔ DXF com o **ODA File Converter**
(gratuito, Open Design Alliance) e edita o DXF com o `ezdxf`. Sem ele, o CADX funciona só com DXF.

Instalação (uma vez): https://www.opendesign.com/guestfiles/oda_file_converter
ou `winget install ODA.ODAFileConverter`. O CADX procura o executável em:
`%ODAFC_PATH%`, `C:\Program Files\ODA\ODAFileConverter*\`, `%LOCALAPPDATA%\Programs\ODAFileConverter\`
e `cadx\tools\`.

## Uso

Interface no estilo CAD: **linha de comando** embaixo (digite em qualquer lugar; `Enter` ou `Espaço` executa,
`Enter` vazio repete o último comando, `Esc` cancela, botão direito = `Enter` dentro de um comando).

**Seleção:** clique adiciona; `Shift`+clique tira; arrastar no vazio da esquerda→direita = janela (só o que fica
inteiro dentro), direita→esquerda = cruzamento (o que tocar); `Ctrl+A` tudo; `Esc` limpa. Arrastar um objeto
selecionado move a seleção. Pan: botão do meio ou `Alt`+arrastar.

| Grupo | Comandos (botão ou digitado) |
|---|---|
| Desenhar | Linha `L` · Polilinha `PL` (`F` fecha) · Retângulo `REC` · Círculo `C` (raio ou `D<valor>`) · Arco 3 pontos `A` · Texto `T` (`A` = altura) · Cota linear `DLI` · Cota alinhada `DAL` |
| Modificar | Mover `M` · Copiar `CO` · Girar `RO` · Escala `SC` · Espelhar `MI` (`S/N` apaga originais) · Offset `O` · Aparar `TR` · Estender `EX` · Apagar `E`/`Del` · Desfazer `Ctrl+Z`/`U` · Refazer `Ctrl+Y` |
| Pontos | clique ou `x,y` · `@dx,dy` · `@dist<ângulo` · só a distância (na direção do cursor) |
| Auxílios | `F3` OSNAP (extremidade, meio, centro, quadrante, interseção, inserção) · `F8` ORTO (`Shift` inverte) · `F7` grade · `LWT` espessuras de linha |
| Ver | roda · `+`/`−` · setas · `Z` ⏎ ou duplo clique no botão do meio = extensão · *Fundo* `B` · Localizar `Ctrl+F` · Medir `DI` |
| Layers | aba *Layers*: liga/desliga; clique no nome = layer atual; *Novo* ou `LN` cria layer (nome + cor ACI); painel *Propriedades* troca o layer da seleção |
| Layouts | abas *Model / Layout…*; duplo clique num viewport = MSPACE (edita o model por ali); `PS` volta; viewport **travado** (como no template Araxá): zoom e pan movem a folha e a escala fica; `VT` destrava para reenquadrar (zoom/pan) e `EV` define a escala 1:N; ao salvar o enquadramento é gravado e o viewport volta travado. *⧉ Duplicar layout* ou `DL` (com a aba do layout aberta) cria uma folha nova copiando a atual. **Botão direito na aba**: duplicar, PDF da folha, PDF de todas, excluir (pendente até salvar, `Ctrl+Z` desfaz; o arquivo mantém pelo menos um layout) |
| Carimbo e logo | aba *Carimbo* (com uma folha aberta): campos do carimbo, revisões e rótulos de vista; ☑ = mesmo valor em todas as folhas. *Logo do cliente…*: PNG/JPG vira desenho (hachuras) no bloco `LOGO_CLIENTE`, em todas as folhas. *Importar model*: copia o model de outro DWG/DXF |
| Saída | *Salvar* `Ctrl+S` (DWG/DXF) · *PDF ▾*: folha atual (`PLOT`) ou **todas as folhas num PDF só** (`PDFTODAS`; uma página por layout, na ordem das abas, cada uma no tamanho e escala do seu page setup) · *CSV* (atributos, blocos, textos, layers) · *PNG* · *SVG* |

O DWG é gravado na **mesma versão** do arquivo de origem.

**Como trabalhar (recomendado):** desenhar e editar no **Model**; os layouts são as folhas de entrega (carimbo,
viewport travado na escala, plotagem). Ajuste no desenho pelo layout: duplo clique no viewport e edite (o que é feito
ali vai para o model). O carimbo é um bloco dinâmico com vários formatos (A0–A4); só o estado visível aparece.

**Folha nova:** abra a aba de uma folha do padrão (ex.: FL-01) → *⧉ Duplicar layout* (`DL`) → confirme o nome sugerido
(FL-03, o próximo livre) → duplo clique no viewport → `VT` → `EV 100` (escala) e pan até a região → *Salvar*.
Proteções: layout novo é sempre cópia de um existente (folha, carimbo, viewports e plotagem do padrão, nunca em branco);
nome repetido ou com caractere proibido (`< > / \ " : ; ? * | , = `` ` ``) é recusado na hora; a folha nova fica marcada
com `*` até salvar e `Ctrl+Z` a desfaz; layouts existentes não são apagados nem renomeados pelo CADX; o servidor confere
o pedido inteiro antes de gravar (tudo ou nada) e grava sempre uma cópia `_AAAAMMDD_HHMM`.

**Projeto novo no padrão Araxá (modelo padrão):**
1. *Abrir* `modelos/MODELO_ARAXA_A1.dwg` (ou `.dxf` na web), na pasta de documentos do OneDrive: capa (01) + folha (02) A1,
   carimbo com textos-guia, logo Araxá (bloco `LOGO_ARAXA`, desenho), tabela de revisões, legenda/notas/codificação
   padrão, biblioteca de blocos do unifilar e o espaço do logo do cliente. Nunca é alterado: cada gravação gera `MODELO_ARAXA_A1_AAAAMMDD_HHMM`.
2. *Importar model* → o DWG/DXF com o desenho (ex.: o unifilar de outro projeto). Só o model vem; layouts não.
3. Aba *Carimbo*: preencher projeto, endereço, Nº Araxá, data, elaborado/verificado/aprovado (☑ todas as folhas);
   título e folha nº por folha (desmarque o ☑). *Logo do cliente…* → PNG/JPG do cliente.
4. **O desenho é feito só no Model.** O layout é a prancha (carimbo, legenda, notas, referências); o viewport só mostra
   um recorte do model. Para pôr na folha: selecione no Model o que vai aparecer → *Na folha ▾* (comando `NF`) →
   *Folha 02* ou *＋ Nova folha*. O viewport principal da folha enquadra a seleção em escala redonda (1:1, 1:2,5, 1:5…
   em unidades do desenho por mm de papel) e fica travado. Folha nova ganha o Nº e o total (/NN) no carimbo sozinha.
   No layout não se desenha nem se edita o model; ajuste fino do recorte: duplo clique no viewport → `VT` → zoom/pan ou `EV`.
   Folha com vários viewports: o menu lista cada um (tamanho e escala). **Viewport novo**: *Na folha ▾* → *＋ novo viewport*
   (ou botão direito na aba, ou `MV` na folha) → clique os dois cantos na prancha; ele já nasce enquadrando a seleção
   do Model (sem seleção, o model todo), em escala redonda e travado. Grava ao salvar; Ctrl+Z desfaz.
   **Apagar viewport**: na folha, clique no viewport (fica laranja) → `Delete` (ou o botão no painel). Sai só a janela
   da folha; o model não muda. Ctrl+Z desfaz; grava ao salvar.
   **Papel da folha** (títulos, notas, linhas, tabelas desenhadas no layout): edita-se na aba da folha como no Model —
   selecionar, apagar, mover, copiar, trocar layer, texto novo (altura em mm do papel). Com viewport ativo (duplo clique
   nele) só se ajusta o recorte. Folha com alteração não gravada: salve antes de duplicá-la.
5. *Salvar*. Para outro cliente, repetir a partir do modelo (ou trocar só logo e campos num projeto existente).

O modelo é gerado de um desenho entregue: `python tools/gerar_modelo_padrao.py <exemplo> <pasta> [--logo-araxa <png>]`
(atual: a partir do `8656-BS-000-E0-DI-0001-00` e do `modelos/logo ara.png`). Mudou o padrão da empresa? Gere de novo a partir de um desenho no padrão novo.

### Diagrama unifilar BESS gerado por dados

`python tools/gerar_unifilar.py <dados.json> <MODELO_ARAXA_A1.dxf> <saida.dxf>` desenha o unifilar inteiro de uma usina
BESS (SU em circuitos de 34,5 kV) sobre o modelo padrão: o JSON é a fonte única (comprimentos, cabos, SU futuras);
potências por trecho, totais, MWh e contagens são calculados. Exemplo de dados: `unifilar/8656_BESS_Milagres.json` na
pasta de documentos do OneDrive (dado de cliente, fora do repositório).

- **02 Diagrama geral** — uma coluna por circuito, de cima para baixo como a energia caminha (SE → linha aérea → SU1 →
  SU3), potência acumulada em cada trecho, BESS agrupados, SU futura tracejada e os números da usina em destaque.
- **03 SU típica** — faixas por nível de tensão (MT · BT · CC): o trafo fica na divisa MT/BT e os PCS na divisa BT/CC;
  ficha técnica e variantes (SU de passagem C+C+V, de ponta C+V).
- **04 Circuitos** — trecho-tipo A…E e tabela de cabos de todos os circuitos, com barra de comprimento e totais.

Cores por nível de tensão em layers `ARX-UNI-*` e espessura diferente por nível (no PDF monocromático a hierarquia
continua pela espessura e tipo de linha). Usa os símbolos da biblioteca do modelo; símbolo que faltar vira um quadrado
com o nome.

Documento de teste: `CADX_TESTE_ARAXA.dwg/.dxf` na pasta de documentos do OneDrive (gerado por
`python tools/gerar_documento_teste.py <dwg no template> <pasta>`).

O que é desenhado: linhas, polilinhas (com bulge), arcos, círculos, elipses, splines, pontos, sólidos, hachuras
(linhas reais do padrão; densa demais vira preenchimento translúcido), textos com alinhamento, blocos aninhados com
atributos, cotas e leaders (pelo bloco gravado pelo CAD), tipos de linha tracejados e cor por layer/bloco/entidade.
A aba *Arquivo* lista os tipos de entidade e marca os não desenhados (3DSOLID, IMAGE, XLINE…).

## Arquitetura

```
frontend/   index.html, app.js, style.css   editor em canvas 2D, sem framework
            engine/worker.js  motor da versão web: Pyodide num Web Worker rodando backend/webcore.py
backend/    app.py      API FastAPI (/api/open, /api/save, /api/download, /api/plot, /api/extract, DELETE /api/session)
            drawing.py  desenho → JSON para a tela; valida e aplica as edições (update/add/delete/ops por handle)
            plot.py     plotagem pelo addon de desenho do ezdxf: PDF (PyMuPDF, local) ou SVG (web → PDF no navegador)
            webcore.py  as mesmas operações da API, sem servidor (usado pela versão web; testado no pytest)
            dwg_io.py   única camada que conhece DWG (conversor ODA)
tests/      test_api.py, test_validacao.py, test_webcore.py  ponta a ponta + um teste por achado da validação
tools/      validar_lote.py  bateria em lote: abre, salva sem editar e compara estrutura (CSV)
            gerar_documento_teste.py  documento de teste no template Araxá (carimbo, A1, 2 folhas) a partir de um DWG real,
                             sem dado do projeto de origem
            gerar_modelo_padrao.py  MODELO_ARAXA_A1 (capa + folha, carimbo com textos-guia, blocos, espaço do logo)
                             a partir de um desenho entregue no padrão
            gerar_unifilar.py  diagrama unifilar BESS (geral, SU típica, circuitos) a partir de um JSON de dados
            build_web.py     monta a versão web estática (dist/)
```

O cliente manda só o **diff** (entidades alteradas, novas e apagadas, e operações de transformação/cópia/
apagar/layer por handle); o servidor **valida tudo antes** (valor inválido = 422 e nada é aplicado), aplica no
documento original e, se a gravação falhar, recarrega o estado anterior. Tudo que o editor não entende é preservado.
Sessões são liberadas ao fechar a aba, após 4 h sem uso ou acima de 12 abertas.

## Publicação (deploy)

Repositório: https://github.com/DarciCJr/cadx. A cada push em `main`, o GitHub Actions
(`.github/workflows/deploy.yml`) roda os testes, monta a versão web com `python tools/build_web.py dist`
e envia `dist/` por FTP para a Hostinger (`public_html/cad/`, detectado sozinho).

Secrets do repositório (Settings › Secrets and variables › Actions): `FTP_SERVER`, `FTP_USERNAME`, `FTP_PASSWORD`
(os mesmos dos repositórios `curto`/`bess`). Variáveis opcionais: `FTP_SERVER_DIR`, `FTP_PROTOCOL`, `FTP_PORT`.

Testar a versão web localmente: `python tools/build_web.py dist` e `python -m http.server -d dist 8790`
(abrir http://127.0.0.1:8790; sem `/api`, a página entra no modo navegador).

O build fixa as versões: Pyodide (em `tools/build_web.py`, carregado da jsDelivr) e ezdxf (`requirements.txt`, wheel
baixado do PyPI com sha256 conferido e servido pelo próprio site). A fonte DejaVu Sans (`frontend/engine/fonts`,
licença livre em `LICENSE-DejaVu.txt`) é usada no texto do PDF, porque o navegador não expõe fontes do sistema.

## Caminho para DWG na web

O ODA File Converter gratuito não cobre uso em serviço/servidor. Opções: associação ODA (Drawings SDK, que tem versão
WebAssembly), Autodesk Platform Services (Design Automation, cobra por uso) ou LibreDWG (GPL, gravação DWG limitada).
Só `backend/dwg_io.py` muda.

## Limitações conhecidas

- Propriedades editáveis só em LINE, TEXT, MTEXT, CIRCLE, ARC, LWPOLYLINE; os demais objetos aceitam só
  transformação, cópia, apagar e trocar layer. No papel (layout) não se desenha: dá para ver, medir, plotar,
  duplicar o layout e reenquadrar viewport.
- Aparar/Estender só em LINE; Offset em linha, círculo, arco e polilinha sem arcos.
- Logo do cliente: o fundo branco/transparente sai; logo branco sobre fundo colorido precisa de versão com fundo.
  Até 16 cores; imagem muito detalhada é reduzida. O logo aparece na tela depois de salvar.
- Importar model grava na hora uma cópia nova (não entra no `Ctrl+Z`): para desfazer, reabra a gravação anterior.
- Os quadros OLE (logos/tabelas colados no AutoCAD) chegam vazios quando o desenho vem em DXF; por isso o modelo
  padrão traz o logo Araxá como desenho (`LOGO_ARAXA`).
- PDF como o CAD: layers "não plotar" (Defpoints, avisos da folha) não saem; monocromático deixa tudo preto, menos
  os blocos `LOGO_*`, que saem coloridos. Cinza de penas (ex.: cor 9) sai preto.
- Reenquadrar viewport não entra no `Ctrl+Z` (para voltar, `EV` com a escala anterior, ou feche sem salvar) e não vale
  para viewport girado ou em 3D. Na cópia do layout, campos (FIELD) dos atributos viram texto fixo.
- MTEXT quebra as linhas pela largura do quadro medindo em Arial: a quebra pode cair numa palavra diferente da do AutoCAD.
- PDF e CSV usam o último estado **salvo** (ou aberto): salve antes para incluir as edições.
- Texto exibido em Arial (sem fontes SHX); MTEXT exibido sem formatação interna, mas a formatação é
  preservada ao mover; editar o conteúdo pelo painel a substitui por texto simples.
- 3DSOLID/REGION (ACIS), IMAGE e similares não são desenhados (são preservados). Viewport com recorte
  poligonal aparece como retângulo; vista 3D aparece como vista de topo.
- Sessões ficam na memória do servidor (local) ou da aba (web): fechou, precisa reabrir o arquivo.
- Versão web: só DXF; desenho muito grande abre mais devagar que na versão local (Python no navegador).
- Ainda não validado com DWGs reais da Araxá no AutoCAD (passo 3 do Validacao_CADX.pdf).
