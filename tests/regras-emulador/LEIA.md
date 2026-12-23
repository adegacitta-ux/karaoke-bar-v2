# Testes no emulador do Firebase (sem tocar no banco real)

- `admins-google.test.mjs`: as regras de `database.rules.json` (login do DJ, donos dos pedidos, campos aceitos, votos).
- `fluxo-firebase.test.mjs`: as páginas num navegador ligado aos emuladores (dois DJs, Subir/Descer, recarregar a página, telão...).

Rodam sozinhos no GitHub a cada PR. Para rodar no computador:

```bash
cd tests/regras-emulador
npm install --no-package-lock --legacy-peer-deps
npx playwright install chromium
npm test
```

Precisa de Java 21+. Os testes usam as regras do repositório; as regras publicadas só mudam quando
`database.rules.json` é colado no Console do Firebase.
