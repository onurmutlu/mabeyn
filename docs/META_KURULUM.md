# WhatsApp ve Instagram kurulumu (kendi hesaplarımız)

Bu yol yalnızca **sahibi olduğun** numara ve hesaplar içindir. Başka işletmelerin kendi kendine
bağlanması için Meta Tech Provider statüsü, işletme doğrulaması ve uygulama incelemesi gerekir.

1. developers.facebook.com'da bir uygulama aç; WhatsApp ve Instagram ürünlerini ekle.
2. `.env`: `META_APP_ID`, `META_APP_SECRET` (Instagram ayrı anahtar veriyorsa `INSTAGRAM_APP_SECRET`),
   `META_VERIFY_TOKEN` (en az 16 karakter), `CHANNEL_KEY` (en az 32 karakter). Uygulamayı HTTPS'te çalıştır.
3. Webhook adresi: `https://<alan-adın>/meta/webhook`, doğrulama anahtarı `META_VERIFY_TOKEN`.
   WhatsApp için `messages`, Instagram için `messages` alanına abone ol.
4. WhatsApp: önce Meta'nın test numarasıyla dene. Gerçek kullanım için **ayrı** bir numara ekle.
   Numaranın `phone_number_id` değerini ve kalıcı (system user) erişim anahtarını al.
5. Instagram: Business/Creator hesabı bağla, hesap kimliğini ve erişim anahtarını al.
   Kullanıcı anahtarlarının süresi dolar; yenilenince `channel-add` komutunu tekrar çalıştır.
6. Kanalı ekle (anahtar ekranda sorulur):

```
python -m app.cli channel-add --owner <telegram_id> --kind whatsapp --id <phone_number_id> --label "Destek hattı"
python -m app.cli channel-add --owner <telegram_id> --kind instagram --id <ig_user_id> --label "@siyahkare"
```

7. Panelde işletme bilgilerini doldur, **Dene** sekmesinde test et, asistanı aç.
8. Devredilen sohbetlerin bildirimi Telegram botundan gelir: bota bir kez `/start` yaz.

## Kurallar
- Serbest mesaj yalnızca müşterinin son mesajından sonraki 24 saat içinde gönderilebilir.
- Asistan, konuşma başında yapay zeka olduğunu belirtir; bu satırı kaldırma.
- Veri silme talebi: `python -m app.cli erase --contact <wa_id|igsid>`
