# Secure MCP server

## Authentication and Authorization

### Option 1 : jetons statiques (tests, petit nombre d'utilisateurs)

Le serveur garde une liste fixe de jetons, et chaque client envoie le sien dans l'en-tête `Authorization: Bearer ….`


```python
from fastmcp.server.auth import StaticTokenVerifier, require_scopes

auth = StaticTokenVerifier(
    tokens={
        "tok-alice": {"client_id": "alice", "scopes": ["read", "admin"]},
        "tok-bob":   {"client_id": "bob",   "scopes": ["read"]},
    },
    required_scopes=["read"],          # droit minimal pour se connecter
)
mcp = FastMCP("mcp-server", auth=auth)

@mcp.tool(auth=require_scopes("admin"))   # outil réservé aux admins
def reset() -> str: ...

```

Côté client : Client("http://127.0.0.1:8000/mcp", auth="tok-alice").


- `Avantages` : solution très simple, et require_scopes permet déjà des droits différents selon l'outil.
- `Limites` : les jetons sont écrits dans le code ou la configuration, sans date d'expiration, et il faut redémarrer le serveur pour en révoquer un. À éviter en production ; si vous l'utilisez, chargez au moins les jetons depuis une variable d'environnement.

### Option 2 : jetons JWT signés (JWTVerifier)

Le serveur ne stocke aucun jeton : il vérifie la signature, l'émetteur (issuer), le destinataire prévu (audience), la date d'expiration et les droits (scopes) de chaque jeton.

```python
from fastmcp.server.auth import JWTVerifier

auth = JWTVerifier(
    jwks_uri="https://idp.example/.well-known/jwks.json",  # ou public_key="..."
    issuer="https://idp.example",
    audience="mcp-server",
    required_scopes=["mcp:read"],
)

```

- `Avantages` : les jetons expirent, aucun secret n'est stocké sur le serveur, et vous pouvez brancher n'importe quel fournisseur d'identité qui émet des JWT.
- `Limites` : il faut un émetteur de jetons, qu'il s'agisse de votre fournisseur d'identité ou d'un petit service interne. Pour les tests, la classe RSAKeyPair de FastMCP permet d'en générer.

### Option 3 : OAuth 2.1 avec le fournisseur d'identité de l'organisation (recommandé en production)

C'est le mécanisme prévu par la spécification MCP. Le client (Claude Desktop, Claude Code…) ouvre une page de 
connexion dans le navigateur, l'utilisateur s'authentifie (avec MFA si elle est configurée), puis le client reçoit un jeton. 
FastMCP fournit des modules prêts à l'emploi : KeycloakAuthProvider, AzureProvider (Entra ID), OIDCProxy (tout fournisseur OpenID Connect), 
ainsi que Google, GitHub, Auth0, AWS et d'autres.

```python
from fastmcp.server.auth.providers.keycloak import KeycloakAuthProvider

auth = KeycloakAuthProvider(
    realm_url="https://sso.example/realms/casd",
    base_url="https://mcp.example",       # URL publique du serveur MCP
    required_scopes=["mcp:read"],
)
```

Avantages : les comptes et les droits restent ceux de l'annuaire existant, avec authentification unique (SSO), MFA, révocation centralisée et traçabilité par utilisateur.
Limites : il faut déclarer une application chez le fournisseur d'identité et exposer le serveur en HTTPS.

### Option 4 : protection réseau, à combiner avec les options précédentes

Ces mesures complètent l'authentification mais ne la remplacent pas :

- Écoute locale : le serveur écoute sur 127.0.0.1 par défaut, ce qui est déjà le cas. Ne passez à 0.0.0.0 que derrière un proxy.
- Chiffrement (TLS) : les jetons circulent en clair sans HTTPS. Placez un reverse proxy (nginx, Traefik, IIS) devant le serveur.
- Restrictions réseau : pare-feu, VPN, liste d'adresses IP autorisées, éventuellement authentification par certificat client (mTLS) au niveau du proxy.

### Recommandation
Développement : l'option 1, avec les jetons dans une variable d'environnement.
Production : l'option 3 (ou l'option 2 si les clients sont des programmes et non des personnes), derrière HTTPS (option 4), avec des droits par outil via require_scopes.