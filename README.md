<p align="center"><img src="docs/icon.png" width="120" alt="RdX Explorer"></p>

# RdX Explorer

![versão](https://img.shields.io/badge/vers%C3%A3o-1.0.0--beta.2-orange) ![licença](https://img.shields.io/badge/licen%C3%A7a-MIT-blue)

<p align="center"><a href="https://github.com/Rhada84/RdX-Explorer/releases"><img src="https://img.shields.io/badge/%E2%AC%87%EF%B8%8F%20BAIXAR-Releases-brightgreen?style=for-the-badge" alt="Baixar"></a></p>
<p align="center"><b><a href="https://github.com/Rhada84/RdX-Explorer/releases">➡ Para baixar o port, clique aqui (aba Releases)</a></b></p>

> **Beta:** em testes. Pode haver bugs; [abra uma issue](../../issues) se encontrar algum.

Gerenciador de arquivos, extrator e leitor de documentos para o **R36S** (e clones RK3326) com **dArkOS**, feito em Python puro + SDL2. Roda como *port* no EmulationStation, sem instalar nada além do que o dArkOS já traz.

*File manager, archive extractor and document reader for the R36S (RK3326 clones) running dArkOS. Pure Python + SDL2, installs as an EmulationStation port. (English summary at the bottom.)*

| Lista (854x480) | Operações (Y) | Teclado na tela |
|---|---|---|
| ![lista](docs/screenshots/lista_854.png) | ![operações](docs/screenshots/operacoes_854.png) | ![teclado](docs/screenshots/teclado_854.png) |

| Leitor de DOCX | Leitor de PDF | Leitor de planilhas |
|---|---|---|
| ![docx](docs/screenshots/docx_854.png) | ![pdf](docs/screenshots/pdf_854.png) | ![xlsx](docs/screenshots/xlsx_854.png) |

| Tema noite | Opções |
|---|---|
| ![escuro](docs/screenshots/tema_escuro_854.png) | ![opções](docs/screenshots/opcoes_854.png) |

| Senha do ZIP | English | Español |
|---|---|---|
| ![senha](docs/screenshots/senha_854.png) | ![en](docs/screenshots/confirm_en_854.png) | ![es](docs/screenshots/operacoes_es_854.png) |

| Painel web (QR Code) |
|---|
| ![painel](docs/screenshots/painel_web_640.png) |

## Recursos

- **Extrai** zip, 7z, rar (inclui rar5), tar, tar.gz/bz2/xz/zst, cab, iso, lzh e cpio (via libarchive).
- Mostra o tamanho descompactado e **avisa se não cabe** no espaço livre.
- **Extração em lote**: marque vários arquivos com X e extraia todos de uma vez.
- Escolha do destino (ao lado, em subpasta, ou outra pasta) e opção de **apagar o original** depois, só se tudo foi extraído.
- **Leitor de PDF, DOCX e planilhas** (`.xlsx`, `.csv`, `.tsv`, em tabela com colunas alinhadas e várias abas), além de arquivos de texto (`.txt`, `.log`, `.json`, `.sh`...). Letra em 5 tamanhos, tema claro/escuro/sépia, lembra onde você parou.
- **Operações com arquivos**: copiar, recortar, colar, renomear, excluir e nova pasta, com progresso e cancelamento, e teclado na tela.
- Lista **todos os arquivos** (menos os ocultos e de sistema); dá para limitar a compactados e documentos em *Opções*.
- **Extrai ZIP, 7z e RAR com senha** (7z/RAR via 7-Zip embutido): pede a senha no teclado na tela, tenta de novo se errar e reaproveita a senha no lote.
- **Painel web com QR Code**: START > *Painel web* mostra um QR Code; escaneie com o celular (mesmo Wi-Fi) e gerencie os arquivos do console pelo navegador: baixar, enviar (upload), renomear, excluir e criar pastas. Chave aleatória por sessão, só acessa a pasta `/roms` e o servidor só roda enquanto a tela do painel está aberta.
- **3 idiomas**: Português (BR), English e Español (troca em *Opções*).
- Tema **dia/noite**, ordenação por nome/data/tamanho.
- Telas **640x480 e 854x480** (e outras: a interface se ajusta), com ajuste manual de resolução e teste com reversão automática.
- **Botões configurados no primeiro uso**, por tipo de controle, com suporte a L/R, SELECT e **analógico**.
- **START + SELECT** sai do app.

## Instalação

1. Baixe o zip da versão mais recente em [Releases](https://github.com/Rhada84/RdX-Explorer/releases) (ou clone este repositório).
2. Copie para a pasta `ports` do cartão (partição EASYROMS):
   - `ports/RdX Explorer.sh`
   - `ports/RdXExplorer/` (pasta inteira)
3. No EmulationStation, atualize a lista de jogos e abra **Ports > RdX Explorer**.
4. (Opcional) Ícone: copie `ports/images/` para `/roms/ports` e cole o bloco de `ports/gamelist-trecho.xml` no seu `gamelist.xml`.

Na primeira abertura o app pede cada botão uma vez (CIMA, BAIXO, ESQUERDA, DIREITA, A, B, START, X, Y, SELECT, L, R e analógico; os últimos são opcionais).

## Controles

| Botão | Lista de arquivos |
|---|---|
| Direcional / analógico | mover |
| Esq/Dir ou **L/R** | pular uma página |
| **A** | abrir pasta, extrair arquivo, ler PDF/DOCX/planilha/texto |
| **B** | voltar uma pasta |
| **X** | marcar / desmarcar (arquivo ou pasta) |
| **Y** | operações: copiar, recortar, colar, renomear, excluir, nova pasta |
| **SELECT** | ordenar (Nome / Data / Tamanho) |
| **START** | menu: extrair marcados, marcar tudo, **Opções**, sair |
| **START + SELECT** | sair |

No **leitor**: Cima/Baixo rola (em planilhas, Esq/Dir move as colunas), Esq/Dir/L/R muda de página, X/Y aumenta/diminui a letra, A troca o tema, START vai ao início/fim, B fecha.

Mais detalhes em [`ports/RdXExplorer/LEIAME.txt`](ports/RdXExplorer/LEIAME.txt).

## Limitações

- Arquivos em várias partes (`.part1.rar`, `.7z.001`) também não.
- O leitor mostra só texto: imagens do DOCX aparecem como `[imagem]`; PDF escaneado (só imagem) e PDF protegido não abrem; `.doc` e `.xls` antigos precisam ser salvos como `.docx` / `.xlsx`.
- Planilhas: mostra o valor já calculado das fórmulas (não recalcula), até 20 000 linhas e 100 colunas por aba.
- Pastas do primeiro nível (`/usr`, `/roms`...) não podem ser apagadas, movidas ou renomeadas.

## Problemas

Veja o `log.txt` dentro de `ports/RdXExplorer/` (ele registra a tela detectada e os botões sem função) e abra uma *issue* com o conteúdo. Para refazer os botões: **START > Opções > Configurar botões**. Se a imagem sair pequena ou cortada: **START > Opções > Ajustar tela**.

## Como funciona

- `ports/RdXExplorer/explorer.py`: interface (SDL2 e SDL2_ttf via `ctypes`), navegação, extração (libarchive via `ctypes`) e operações com arquivos.
- `ports/RdXExplorer/rdx_docs.py`: leitores de PDF (parser próprio: Flate/LZW, fontes com ToUnicode, ordem de leitura), DOCX e XLSX/CSV (zipfile + ElementTree).
- Requer Python 3, SDL2, SDL2_ttf e libarchive, que já vêm no dArkOS.

## Versões

Veja o [CHANGELOG](CHANGELOG.md). A versão instalada aparece em **START > Opções**.

## Licença

[MIT](LICENSE) © 2026 Rhadaxx

---

## English summary

**RdX Explorer** is a file manager, archive extractor and PDF/DOCX/XLSX/CSV/text reader for the R36S (RK3326 clones) on dArkOS. Pure Python with SDL2 through `ctypes`, no pygame. Features: extraction of zip/7z/rar/tar and more with free-space check, batch extraction, password-protected ZIP/7z/RAR (asks for the password with an on-screen keyboard), web panel with QR Code (manage files from your phone's browser over Wi-Fi), 3 languages (Português BR, English, Español), copy/cut/paste/rename/delete with an on-screen keyboard, light/dark themes, 640x480 and 854x480 screens, first-run button mapping with L/R/SELECT/analog support, START+SELECT to quit.

Install: copy `ports/RdX Explorer.sh` and `ports/RdXExplorer/` to the `ports` folder of the EASYROMS partition, refresh the game list and open *Ports > RdX Explorer*.
