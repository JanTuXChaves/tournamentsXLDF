# Plano de Implementação e Próximos Passos — Sistema Kudow

Este plano consolida o que já foi concluído e organiza o roteiro técnico detalhado para retomada na pasta `C:\Users\USER\Documents\GitHub\tournamentsXLDF`.

---

## ✅ Fase 0 — Concluído

1. **Passo 1 — Correções e Higienização do Backend**:
   - Restaurada a rota `GET /eventos/{evento_id}/inscricoes/sem-par` (e alias `/inscricoes-sem-par`) em `kudow/backend/routers/eventos.py`.
   - Padronizados os diretórios de mídia (`MEDIA_DIR`, `CERTIFICADOS_DIR`, `PDF_DIR`) com caminhos absolutos baseados em `BACKEND_DIR` em `atletas.py`, `entidades.py` e `eventos.py`, evitando a criação de pastas `media/` e `kudow.db` órfãs fora de `kudow/backend/`.
   - Implementada a separação de atletas da mesma academia (`entidade_id`) e distribuição uniforme de *Byes* na 1ª rodada em `gerar_chaves` (`eventos.py`).
   - Corrigido o modelo `ConfiguracaoTaxas` e compatibilizado o retorno de `obter_resumo_financeiro_entidade` em `financeiro.py`.
2. **Passo 2 — Integração do App Android com a API**:
   - Criado o `KudowApiClient` e expandida a interface `KudowApiService.kt` com todas as rotas REST de eventos, faturas, PIX, pesagem e administração.
   - Conectadas as telas de `MainActivity.kt` à API real com *fallback* offline automático e cópia do código PIX Copia e Cola.

---

## 📋 Roteiro para as Próximas Sessões

### Fase 1 — Organização do Workspace e Commit Inicial (5 min)
- [ ] **1.1.** Abrir diretamente a pasta `C:\Users\USER\Documents\GitHub\tournamentsXLDF` em **File > Open Folder...** na IDE.
- [ ] **1.2.** No GitHub Desktop, revisar e fazer o commit/push das alterações em `KudowApiService.kt` e `MainActivity.kt`.
- [ ] **1.3.** Adicionar `*.db` ao `.gitignore` caso não queira que dados locais de testes sejam versionados a cada execução do servidor.

---

### Fase 2 — Validação End-to-End (Backend + Frontend Web) (20–30 min)
Testar o fluxo completo de um dia de torneio usando o servidor unificado (`iniciar_servidor.bat`):

- [ ] **2.1. Seed de Homologação**:
  - Executar `python seed.py --reset --torneio32` dentro de `kudow/backend` para popular categorias oficiais, o usuário `master@kudow.com` e o torneio de 32 atletas.
- [ ] **2.2. Fluxo de Inscrição e Pesagem Oficial**:
  - Validar no painel do evento (`EventoDetail.jsx`) a listagem de atletas inscritos, aferição de peso na balança (`VALIDAR`, `REENQUADRAR`, `REPROVAR`) e consulta de atletas sem par (`GET /eventos/{id}/inscricoes/sem-par`).
- [ ] **2.3. Sorteio de Chaves e PDFs**:
  - Gerar as chaves (`POST /eventos/{id}/gerar_chaves`) e verificar se atletas de entidades diferentes foram intercalados na 1ª rodada e se a disputa de 3º lugar foi gerada.
  - Testar o download dos 3 relatórios oficiais em PDF:
    - Chaves (`GET /eventos/{id}/pdf`)
    - Súmula da Luta (`GET /eventos/partidas/{id}/sumula-pdf`)
    - Relatório de Pódio (`GET /eventos/{id}/podio-pdf`)
- [ ] **2.4. Mesa de Controle e Placar Ao Vivo (WebSocket)**:
  - Abrir `PlacarControle.jsx` e `Placar.jsx` em duas abas para validar a sincronização em tempo real de pontos, punições (Shidos), cronômetro e propagação automática de vencedor/perdedor da Semifinal para a Final e Disputa de 3º Lugar.

---

### Fase 3 — Testes e Evolução do App Android (30–40 min)
Com o servidor rodando na rede local (`http://<IP_DA_MAQUINA>:8000`):

- [ ] **3.1. Compilação e Execução no Emulador / Dispositivo Físico**:
  - Compilar o APK de debug (`gradlew assembleDebug` em `kudow/android-app`).
  - Testar o botão `⚙️ Servidor` na tela de login (`MainActivity.kt`) apontando para `http://10.0.2.2:8000` (emulador) ou para o IP Wi-Fi do computador.
- [ ] **3.2. Persistência Local de Sessão (`SharedPreferences` / `DataStore`)**:
  - Salvar o `access_token`, `refresh_token` e a URL do servidor localmente no dispositivo Android para manter o usuário logado ao fechar e reabrir o aplicativo.
- [ ] **3.3. Seleção Dinâmica de Torneio no App Mobile**:
  - Permitir que o atleta ou entidade selecione qual torneio deseja visualizar caso existam múltiplos eventos ativos retornados por `GET /eventos/`.
- [ ] **3.4. Exibição Visual do QR Code PIX no Android**:
  - Além do botão "Copiar Código PIX (Copia e Cola)", decodificar o campo `qr_code_base64` retornado pela API para renderizar a imagem do QR Code na tela de faturas do atleta.

---

### Fase 4 — Homologação Financeira e Preparação para Produção (20–30 min)
- [ ] **4.1. Configuração do `.env` de Produção**:
  - Criar `kudow/backend/.env` a partir de `.env.example` preenchendo `ENVIRONMENT=production`, `SECRET_KEY`, `MP_ACCESS_TOKEN`, `MP_WEBHOOK_SECRET` e `ALLOWED_ORIGINS`.
- [ ] **4.2. Code-Splitting no Frontend (`vite.config.js`)**:
  - Configurar `build.rollupOptions.output.manualChunks` em `vite.config.js` para separar `react`/`react-router-dom` e `lucide-react` em chunks menores.
- [ ] **4.3. Envio de E-mail Real na Recuperação de Senha**:
  - Integrar envio opcional via SMTP (`SMTP_HOST`, `SMTP_USER`, `SMTP_PASS`) em `forgot_password` (`routers/auth.py`) quando configurado no `.env`.

