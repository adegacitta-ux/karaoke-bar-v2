# Teste das regras no emulador (sem tocar no banco real)

Confere, no emulador do Realtime Database, que a lista `bares/{bar}/admins` (login do DJ com Google)
funciona e que clientes anônimos continuam como antes.

```bash
cd tests/regras-emulador
npm i --no-save firebase-tools@14 @firebase/rules-unit-testing firebase --legacy-peer-deps
npx firebase emulators:exec --only database --project demo-karaoke "node admins-google.test.mjs"
```

Precisa de Java 11+. O pedido do cliente depende da hora de Brasília (12h–22h59), então esse caso
muda de resultado esperado conforme o horário em que o teste roda.
