FROM ubuntu:26.04 AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libpappl-dev pkg-config
COPY fichero-network.c .
RUN gcc -std=gnu17 -O2 -Wall -Wextra -Werror -D_FORTIFY_SOURCE=3 -fstack-protector-strong fichero-network.c \
    -o /fichero-network $(pkg-config --cflags --libs pappl cups)

FROM ubuntu:26.04
RUN apt-get update && apt-get install -y --no-install-recommends libpappl1t64 && rm -rf /var/lib/apt/lists/*
COPY --from=build /fichero-network /usr/local/bin/
# Docker gives the shared folder these permissions. Both containers run as different users.
RUN mkdir -m 1777 /run/fichero
USER 65534:65534
ENTRYPOINT ["fichero-network"]
