ARG BUILD_FROM
# hadolint ignore=DL3006
FROM ${BUILD_FROM}

COPY service /etc/s6-overlay/s6-rc.d/service
RUN ln -s /usr/libexec/s6-finish /etc/s6-overlay/s6-rc.d/service/finish \
    && touch /etc/s6-overlay/user-bundles.d/user/contents.d/service
