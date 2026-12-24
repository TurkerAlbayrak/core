# Katkı Rehberi

## Gereksinimler

- [uv](https://docs.astral.sh/uv/) (Python 3.12'yi kendisi kurar)
- Docker Desktop (Compose v2)
- Node.js 22.12+ (frontend)
- [pre-commit](https://pre-commit.com/): `uv tool install pre-commit`

## Kurulum

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait     # PostgreSQL, Redis, migration, API
Invoke-RestMethod http://localhost:8000/ready

cd backend
uv sync                                 # bağımlılıklar + geliştirme araçları
cd ..
pre-commit install                      # commit öncesi kontroller
```

API'yi Docker dışında, yeniden yüklemeli çalıştırmak için (PostgreSQL ve Redis compose'da açıkken):

```powershell
docker compose stop api
cd backend
uv run uvicorn flowcore.main:app --reload
```

## Kontroller

CI'daki kontrollerin aynısı, `backend/` içinde:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest -m "not integration"     # servis gerektirmeyen testler
uv run pytest --cov                     # tümü; compose açık olmalı
```

`integration` işaretli testler gerçek PostgreSQL ve Redis'e bağlanır. Test oturumu başında
`flowcore_test` veritabanı sıfırdan oluşturulup migration'larla kurulur; her test kendi
transaction'ında çalışır ve sonunda geri alınır.

## Frontend

`frontend/` içinde. Geliştirme sunucusu `/api` isteklerini `http://127.0.0.1:8000` adresine
iletir; başka bir adres için `$env:FLOWCORE_API_URL` ayarlanır.

```powershell
npm ci
npm run dev            # http://localhost:5173

npm run lint           # CI'daki kontroller
npm run format:check
npm test
npm run build          # tip kontrolü + derleme
```

API değişince tipler yeniden üretilip commit'lenir (ADR-0011); CI güncel olmayan dosyayı reddeder:

```powershell
npm run gen:api        # src/api/schema.d.ts; API'nin çalışıyor olması gerekmez
```

## Veritabanı migration'ları

Şema yalnızca Alembic migration'larıyla değişir. `backend/` içinde:

```powershell
uv run alembic upgrade head                         # bekleyen migration'ları uygula
uv run alembic revision --autogenerate -m "add x"   # modelden migration taslağı üret
uv run alembic downgrade -1                         # son migration'ı geri al
uv run alembic check                                # model ile şema farkı var mı
```

Üretilen dosyayı mutlaka gözden geçirin: autogenerate trigger, extension ve veri
dönüşümlerini görmez. Model değişip migration eklenmezse `test_models_match_migrations`
testi başarısız olur.

## Branch ve commit

- `main` korumalıdır; doğrudan push yapılmaz.
- Her iş paketi için kısa ömürlü branch: `type/kapsam` (`feat/auth`, `fix/worker-ack`).
- [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): açıklama` —
  İngilizce, emir kipi, en fazla 72 karakter.
  Tipler: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `build`, `ci`.
- Her commit **atomiktir**: tek mantıksal değişiklik, kendi başına derlenir ve testleri geçer.

## Pull request

1. Branch'i güncel `main` üzerine rebase et.
2. PR şablonunu doldur; ilgili issue'yu bağla.
3. CI yeşil ve en az bir onay gelmeden birleştirme yapılmaz.
4. Birleştirme yöntemi **rebase merge**'dür (squash yok); commit geçmişi olduğu gibi korunur.

## Kod kuralları

- `mypy --strict` temiz olmalı; `Any` ve `type: ignore` gerekçesiz kullanılmaz.
- Modüller arası erişim yalnızca `service` katmanı üzerinden yapılır;
  `flowcore.core` hiçbir `flowcore.modules` paketine bağımlı olamaz (`import-linter` ile zorlanır).
- Ayrıntılar: [docs/architecture/07-folders.md](docs/architecture/07-folders.md).
- Yeni davranış testle gelir; bilinen eksikler `TODO` ile işaretlenir.
