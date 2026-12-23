# Pastas automáticas no Google Drive

O Drive recebe os arquivos originais selecionados dos inventários do Moodle, inclusive ZIP, códigos e arquivos de laboratório. O Notebook continua recebendo apenas os formatos que suporta. Teoria e prática ficam na mesma pasta de matéria, com subpastas para sala e aula.

```text
Meus Estudos/
  5º Semestre/
    Redes de Computadores/
      Teoria/Aula 1/...
      Prática/Laboratório 1/...
```

## Preparação local

1. Instale o [rclone oficial](https://rclone.org/downloads/), versão 1.76.1 para Windows amd64. Confira o SHA256 publicado antes de extrair o executável. Coloque apenas `rclone.exe` em `bin/` dentro do diretório privado usado por `MOODLE_STUDY_SYNC_HOME`. O binário não deve ser adicionado ao Git.
2. Crie um cliente OAuth próprio para computador no Google Cloud conforme a seção abaixo. No app, use **Selecionar configuração do Google** para escolher o JSON baixado. Se o download não estiver disponível, a opção de configuração manual permite informar o ID e o segredo exibidos pelo Google. Esses dados são enviados somente ao app local e guardados fora do projeto. Pela linha de comando, use `.\.venv\Scripts\python.exe -m moodle_study_sync.drive_login --client-file CAMINHO_DO_JSON`.
3. Escolha a conta Google e autorize no navegador. A autorização OAuth usa o escopo `drive.file`: permite trabalhar com os arquivos criados pelo rclone, sem acesso geral aos arquivos existentes na conta. O token renovável e os registros de conexão ficam no diretório privado, fora do projeto e do OneDrive. Nunca compartilhe esses arquivos.
4. Use **Atualizar agora**. A primeira cópia pode levar mais tempo e ocupar o tamanho integral dos PDFs originais, incluindo os que precisaram ser reduzidos para entrar no Notebook.

A mesma tarefa diária já instalada coleta o Moodle e atualiza Drive e Notebook. Novas matérias e semestres cadastrados no app entram no Drive automaticamente. Para conferir apenas o Drive com a biblioteca atual, use `.\.venv\Scripts\python.exe -m moodle_study_sync.run --drive-only` com o diretório privado configurado no ambiente.

## Configuração própria do Google

O cliente compartilhado do rclone está sendo desativado durante 2026. O erro `403: rate_limit_exceeded` na tela de login pode indicar que ele atingiu o limite de novas autorizações. O app utiliza um cliente próprio conforme as [orientações oficiais do rclone](https://rclone.org/drive/#making-your-own-client-id), sem depender dessa credencial compartilhada.

1. No [Google Cloud Console](https://console.cloud.google.com/), crie ou escolha um projeto para **Meus Estudos**.
2. Em **APIs e serviços → Biblioteca**, ative a **Google Drive API** nesse projeto.
3. Configure o Google Auth Platform/tela de consentimento com nome do aplicativo, seu e-mail de suporte e contato. Para uma conta pessoal, o público é **Externo**.
4. Use apenas o escopo `https://www.googleapis.com/auth/drive.file`, classificado pelo Google como não sensível. Não é necessário conceder acesso geral ao Drive.
5. Em **Clientes/Credenciais**, crie um **ID do cliente OAuth → Aplicativo para computador** e baixe o JSON. Consulte também as [instruções do Google](https://developers.google.com/workspace/guides/create-credentials#desktop-app).
6. Para a rotina diária, configure o aplicativo como **Em produção**. O modo **Teste** limita a duração do token de renovação a sete dias para esse escopo e exige adicionar a conta à lista de usuários de teste. Publicar o consentimento não publica os arquivos nem o código do projeto.
7. No app local, selecione o JSON e conclua a autorização no Google. Não envie o JSON, o segredo do cliente nem tokens pelo chat ou pelo GitHub.

Se a conta já havia sido conectada durante o modo Teste, conecte-a novamente depois de mudar para Produção. Isso substitui a autorização anterior; a mudança de status sozinha não renova o token já emitido.

O ID do cliente define quais arquivos o escopo `drive.file` consegue ver. O app impede a troca silenciosa desse ID depois de vincular pastas; migrar um Drive existente exige revisão para preservar os arquivos e seus compartilhamentos.

## Compartilhamento e comportamento

Compartilhe no site do Drive a pasta principal ou somente as matérias escolhidas. O sincronizador não torna as pastas públicas nem envia convites. Permissões de compartilhamento são mantidas nas atualizações.

O envio usa `rclone copy --checksum`, seguido de `rclone check --one-way`. O programa compara conteúdo, atualiza arquivos alterados e não remove arquivos extras do Drive. Materiais retirados do Moodle deixam de ser enviados, mas a cópia anterior é preservada. Alterações manuais em arquivos gerenciados podem ser substituídas pela versão do Moodle; guarde anotações pessoais em arquivos separados.

Os nomes das cópias são adaptados às limitações do Windows, inclusive quando o original termina em ponto. O conteúdo é preservado e os nomes de envio ficam registrados para manter as atualizações estáveis. Os links das pastas são consultados no Drive e exibidos nos cartões das matérias.

IDs de pastas e nomes escolhidos são registrados em `private/drive-settings.json`. Se uma pasta já vinculada for excluída ou perder acesso, a rotina pede conferência em vez de criar outra silenciosamente. Uma falha no Drive não impede o envio ao Notebook, e uma falha no Notebook não impede a atualização do Drive. O relatório do Drive fica em `private/last-drive.json`; o resultado geral só é considerado concluído quando os serviços habilitados terminam sem pendências.

Bloqueios temporários de acesso a arquivos locais são repetidos automaticamente, com até quatro tentativas e espera curta. Se o bloqueio persistir, a matéria fica pendente e as demais continuam; o programa não altera permissões do Windows para contornar o problema.

O computador precisa estar ligado, conectado à internet e com a sessão do Windows aberta. Espaço insuficiente no Drive ou revogação do acesso interrompem a cópia e aparecem no relatório.
