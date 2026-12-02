# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). Versionamento [SemVer](https://semver.org/lang/pt-BR/).

## [1.0.0-beta.3] - 2026-12-02

### Adicionado
- **Painel web com QR Code** (START > Painel web): gerencia os arquivos do console pelo navegador do celular na mesma rede Wi-Fi (listar, baixar, enviar, renomear, excluir, nova pasta). Chave aleatória por sessão, restrito a `/roms`, servidor ativo só com a tela aberta. Gerador de QR Code próprio, em Python puro (`rdx_qr.py`), e servidor só com a biblioteca padrão (`rdx_web.py`).
- **7z e RAR com senha**, usando o 7-Zip oficial embutido (`bin/7zz`, ARM64, 7-Zip 26.06 de Igor Pavlov; licença em `bin/License.txt`). Usa o mesmo teclado de senha do ZIP; nada é extraído se a senha estiver errada.

### Alterado
- O pacote cresce ~3 MB por causa do 7-Zip.

## [1.0.0-beta.2] - 2026-11-30

### Adicionado
- **Idioma**: Português (BR), English e Español, em START > Opções > Idioma. Troca na hora e fica salvo; na primeira vez segue o idioma do sistema.
- **Extração de ZIP com senha**: o app pede a senha no teclado na tela (oculta; SELECT mostra), pede de novo se estiver errada, deixa pular o arquivo e reaproveita a senha nos próximos arquivos do lote. A confirmação mostra "Com senha".
- Teclado na tela com ç (português) e ñ (espanhol).

### Alterado
- O rótulo do passo de botão "Y" na configuração agora diz "Y (arquivo)" (antes "Y (ordenar)", que já não era a função).
- 7z e RAR com senha mostravam uma mensagem de que não eram suportados (a beta.3 passou a suportá-los).

## [1.0.0-beta.1] - 2026-11-29

Primeira versão pública (beta).

### Adicionado
- Leitor de planilhas: `.xlsx` (várias abas, datas e porcentagens formatadas, valores de fórmulas) e `.csv`/`.tsv`, em tabela com colunas alinhadas e rolagem horizontal.
- A versão aparece em START > Opções.

### Já incluído nesta versão (desenvolvimento anterior)
- Extração de zip, 7z, rar, tar e outros (libarchive), com cálculo do tamanho descompactado e aviso de espaço.
- Extração em lote, escolha de destino e opção de apagar o original.
- Leitor de PDF, DOCX e arquivos de texto.
- Copiar, recortar, colar, renomear, excluir e nova pasta, com teclado na tela.
- Lista todos os arquivos (menos ocultos/de sistema), com opção para limitar a compactados e documentos.
- Tema dia/noite, ordenação por nome/data/tamanho (SELECT), menu Opções.
- Telas 640x480 e 854x480 (ajuste automático e manual de resolução).
- Botões configurados no primeiro uso, com L/R, SELECT, Y e analógico; START + SELECT sai.
