# Security

Wormhole gives a browser full control of a machine (desktop, shell, files), so security reports matter.

**Report privately:** use GitHub's [private vulnerability reporting](https://github.com/mayukh4/wormhole-hub/security/advisories/new).
Please don't open a public issue. You'll get an answer within a week.

## The model

- One user, one passcode (salted hash), rate-limited login, strict same-site session cookie.
- Browser requests that change something must come from Wormhole's origin; WebSockets check the origin too.
- Strict Content Security Policy; no third-party scripts, fonts or CDNs.
- The Files tab cannot open Wormhole's config or state, and folder zips leave them out.
- Desktop and Home Assistant credentials never leave the server. guacd listens on 127.0.0.1 only.
- Home Assistant calls are limited to an allowlist of services, and the entity must match the service's domain.

Out of scope: someone who knows the passcode. The Terminal is a full shell as your user, by design.

Keep Wormhole on your home network or a VPN such as Tailscale. Don't expose it to the internet.
