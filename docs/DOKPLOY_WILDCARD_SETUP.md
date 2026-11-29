# Dokploy Wildcard Domain Setup (`*.yourdomain.com`)

This guide configures **Tabbycat Multi-Tenant SaaS** on Dokploy so that:
- `https://yourdomain.com` → SaaS Landing Page
- `https://admin.yourdomain.com` → SaaS Owner Admin Portal
- `https://client.yourdomain.com` → Client Portal
- `https://<org>.yourdomain.com` → Isolated Tabbycat Tenant Workspaces (auto-routed with zero manual domain entries)
- Custom domains (e.g. `https://tab.club.org`) → Isolated Tenant Workspaces

---

## 1. DNS Records (Cloudflare or your DNS provider)

Point both the apex and wildcard subdomain to your Dokploy VPS IP:

| Type | Name | Content / Target | Proxy (Cloudflare) |
| :--- | :--- | :--- | :--- |
| `A` | `@` | `<YOUR_VPS_IP>` | DNS Only (or Full Strict SSL) |
| `A` | `*` | `<YOUR_VPS_IP>` | DNS Only (or Full Strict SSL) |

---

## 2. Enable Wildcard TLS (DNS-01 Challenge) in Dokploy Traefik

Let's Encrypt **only** issues wildcard certificates (`*.yourdomain.com`) via **DNS-01 challenge** (HTTP-01 cannot issue wildcards).

1. In Dokploy, open **Settings → Web Server / Traefik → Traefik File (`traefik.yml`)**.
2. Add a DNS-01 certificate resolver (example using Cloudflare):

```yaml
certificatesResolvers:
  letsencrypt-wildcard:
    acme:
      email: admin@yourdomain.com
      storage: /etc/dokploy/traefik/dynamic/acme-wildcard.json
      dnsChallenge:
        provider: cloudflare
        delayBeforeCheck: 10
```

3. In **Traefik Environment** (or Dokploy Traefik container env), add your Cloudflare API Token (with `Zone:DNS:Edit` permission):

```env
CF_DNS_API_TOKEN=your_cloudflare_api_token
```

4. Restart Traefik in Dokploy.

*(If you do not use DNS-01 wildcard certs, you can instead add `yourdomain.com`, `admin.yourdomain.com`, `client.yourdomain.com`, and each `<org>.yourdomain.com` individually in Dokploy's **Domains** tab using `./docker-compose.prod.yml`.)*

---

## 3. Configure the Dokploy Compose Service

1. Create a **Compose** service in Dokploy pointing to `github.com/Taraldinn/tabbycat.git`, branch **`sass-platform`**.
2. Set **Compose Path** to:
   ```text
   ./docker-compose.dokploy.yml
   ```
3. In Dokploy **Environment**, paste (updating values for your domain and secrets):
   ```env
   TABBYCAT_BASE_DOMAIN=yourdomain.com
   TENANT_BASE_DOMAIN=yourdomain.com
   SAAS_ADMIN_SUBDOMAIN=admin
   SAAS_CLIENT_SUBDOMAIN=client
   TRAEFIK_CERT_RESOLVER=letsencrypt-wildcard

   DJANGO_SECRET_KEY=replace-with-a-long-random-secret-key
   TIME_ZONE=Asia/Dhaka

   POSTGRES_DB=tabbycat
   POSTGRES_USER=tabbycat
   POSTGRES_PASSWORD=replace-with-strong-db-password

   DJANGO_SUPERUSER_USERNAME=admin
   DJANGO_SUPERUSER_EMAIL=admin@yourdomain.com
   DJANGO_SUPERUSER_PASSWORD=replace-with-strong-admin-password
   ```
4. Click **Deploy**.

---

## 4. Custom Client Domains (e.g. `tab.nsudc.org`)

1. The client adds `tab.nsudc.org` in `https://client.yourdomain.com/domains/` and sets a `CNAME` record pointing to `<org>.yourdomain.com`.
2. In Dokploy (or Traefik dynamic config), add `tab.nsudc.org` pointing to the `web` service on port `8000` (HTTP-01 SSL works automatically for single custom domains).
