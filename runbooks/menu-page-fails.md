# Menu page fails to load (restaurant list never shows)

## How you know

- Customers say the app "keeps loading" and the restaurant list never
  appears; some get an error page instead.
- From outside the server, `curl http://localhost:18080/api/restaurants`
  hangs and then times out, or fails with "Connection refused" /
  "Connection reset by peer".
- On the server, `apt update` and other outbound calls fail with
  "Temporary failure resolving" errors.

## Check first

Work from the outside in. Each step tells you which layer is broken.

1. **Can customers reach it at all?** From outside:
   `curl -v -m 5 http://localhost:18080/api/restaurants`
   - Healthy: a JSON list of restaurants.
   - **Times out** (no answer at all): something is silently dropping the
     traffic. Go to step 4, the firewall.
   - **Connection refused** (or "reset by peer" through Docker's port
     mapping): the packets arrive, but nothing is listening on that
     address. Go to step 3.
2. **Is the API running?** On the server: `bukka-api status`
   - Healthy: `bukka-api is running`. If it's stopped, check
     `bukka-api logs` and start it.
3. **What address is it listening on?** `ss -ltnp | grep 8080`
   - Healthy: `0.0.0.0:8080` (every interface).
   - Broken: `127.0.0.1:8080`. That only accepts connections from the
     server itself, so outside traffic is refused. Confirm with
     `curl http://127.0.0.1:8080/api/restaurants` (works) and
     `curl http://$(hostname -i):8080/api/restaurants` (refused).
4. **Is the firewall dropping it?** `sudo iptables -L INPUT -n -v`
   - Healthy: policy `DROP` **and** an `ACCEPT tcp dpt:8080` rule.
   - Broken: policy `DROP` with no 8080 rule. The packet counter on the
     policy line goes up each time a customer tries, which is the timeout.
5. **Does DNS work?** `cat /etc/resolv.conf`, then
   `getent hosts deb.debian.org`
   - Healthy: `getent` prints an address.
   - Broken: no answer. Test the configured nameserver directly with
     `dig +time=2 @<nameserver> deb.debian.org`. If it times out, the
     nameserver is wrong or unreachable. Compare with one you know works
     (e.g. the resolver a fresh container gets: `docker run --rm alpine cat /etc/resolv.conf`).

## Fix

1. **Open only the port customers need**, keeping default-deny:
   `sudo iptables -I INPUT 4 -p tcp --dport 8080 -j ACCEPT`
   (insert it before any final rules; never change the policy to ACCEPT).
2. **Listen on every interface.** In `/etc/bukka/api.env`, set
   `BUKKA_HOST=0.0.0.0` (it was `127.0.0.1`), then `bukka-api restart`.
   Fixing it in the env file, not on the command line, is what makes it
   survive restarts.
3. **Point DNS at a working resolver.** Replace the dead nameserver in
   `/etc/resolv.conf` with the one this network provides (here Docker's,
   `192.168.65.7`). Use `sudo tee`, not `sed -i`, because Docker mounts that
   file into the container.
4. **Confirm**: `bukka-api restart`, then from outside
   `curl http://localhost:18080/api/restaurants` returns the list, and on
   the server `getent hosts deb.debian.org` returns an address.

### Has it happened again? (under a minute)

```bash
curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://localhost:18080/api/restaurants   # outside: expect 200
ss -ltn | grep 8080                                  # expect 0.0.0.0:8080
sudo iptables -S INPUT | grep -E -- '-P INPUT|8080'  # expect -P INPUT DROP and a dport 8080 ACCEPT
getent hosts deb.debian.org                          # expect an address
```

## Why it happens

The overnight security change did three separate things. It turned on a
default-deny firewall without allowing port 8080, so customers' packets were
silently dropped: a **timeout**. It also set the API to listen on
`127.0.0.1` only, which is hidden behind the firewall fault: once 8080 was
open, the packets reached the server but nothing was listening on its
network address, so the kernel answered with a reset: **connection refused**.
And it pointed `/etc/resolv.conf` at `192.0.2.53`, an address reserved for
documentation that never answers, so every name lookup (apt, outbound API
calls) failed. A timeout means something in between is dropping traffic; a
refusal means you reached the machine and nothing was there. That difference
tells you which layer to look at next.
