ARG BUILD_FROM
FROM ${BUILD_FROM}

WORKDIR /app
COPY requirements.txt /app/
RUN pip3 install --no-cache-dir -r /app/requirements.txt

COPY koppeling /app/koppeling
COPY run.sh /
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
