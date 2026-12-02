FROM python:3.12-slim

# Programı yönetici hakkı olmayan bir kullanıcıyla çalıştırıyoruz (güvenlik)
RUN useradd -m app
WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Docker Desktop, ctranslate2'nin "çalıştırılabilir yığın" bayrağını reddediyor.
# Bayrağı kapatıyoruz (sürümler aynı kalıyor).
RUN apt-get update \
    && apt-get install -y --no-install-recommends patchelf \
    && rm -rf /var/lib/apt/lists/* \
    && find /usr/local/lib/python3.12/site-packages -name "libctranslate2*.so*" \
       -exec patchelf --clear-execstack {} \;

# Whisper modelini kurulum sırasında indiriyoruz; işçiler açılışta internetten bir şey beklemesin
USER app
ENV HF_HOME=/home/app/hf
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"

COPY --chown=app:app app ./app
COPY --chown=app:app tests ./tests