# Open8030 images

Open8030 is an open radio firmware for the AR8030 (Zephyr, MIT). These images are built from source alone:
no stock firmware goes into them.

Source: Open8030 branch `open8030` at 8920956 = gehee/Open8030 `main` 82d8018 plus two commits
(`AR_EXPLICIT_IO_DOMAINS`; port and ring sizes at build time). Our video uses port 2, so port 2 is the
big port.

| file | profile | md5 |
|---|---|---|
| betafpv-p1-air.img | profiles/betafpv-p1-air.c | b58d108f30d2a5a7b5628600cb7822be |

Rebuild (identical output):

    ./open8030 image --profile profiles/betafpv-p1-air.c --output betafpv-p1-air.img \
      --cflags='-DAR_ROLE_AP -DAR_FACTORY_OPTIONAL -DAR_PINS_BEFORE_FACTORY -DAR_EXPLICIT_IO_DOMAINS
      -DAR_SOCKET_BIG_PORT=2u -DAR_SOCKET_TX_CAPACITY=65536u'

LICENSE is Open8030's (MIT).
