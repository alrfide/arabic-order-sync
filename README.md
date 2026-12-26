# مزامنة طلبات عربية — Arabic Order Sync Automation

**▶ نموذج حي يعمل:** https://alrfide.github.io/arabic-order-sync/ — أرسل Webhook موقّعاً وشاهد منع التكرار ورفض التزوير وإعادة المحاولة حتى Dead Letter (بيانات تجريبية).
![cover](docs/cover.png)

> مشروع عرض (showcase) ببيانات تجريبية، يثبت نمط تكامل إنتاجي كامل: استقبال طلبات متجر عبر Webhook وتسليمها لنظام آخر دون فقد أو تكرار.

## المشكلة
المتاجر العربية تستقبل طلبات من أكثر من قناة (موقع، واتساب، نموذج). النسخ اليدوي يضيّع طلبات ويكرّرها، وإذا تعطّل النظام المستقبِل لحظة وصول الطلب ضاع الطلب، وأرقام الهواتف تصل بأرقام عربية (٠٧٧١…) وصيغ محلية مختلفة فتفشل الإشعارات.

## الحل
خط أنابيب تكامل واحد موثوق:
1. **تحقق توقيع HMAC-SHA256** بمقارنة ثابتة الزمن — الطلب المزوّر يُرفض قبل أي معالجة.
2. **تطبيع عربي**: أرقام عربية/فارسية إلى غربية، هاتف محلي إلى صيغة دولية، حسابات `Decimal` دقيقة، ورفض أي إجمالي لا يطابق مجموع الأصناف.
3. **عدم تكرار (Idempotency)**: سجل SQLite بمفتاح رقم الطلب؛ إعادة إرسال الـWebhook نفسه لا تسلّم الطلب مرتين أبداً.
4. **إعادة محاولة بتراجع أسي** (2، 4، 8… حتى 300 ثانية) ثم **Dead Letter** موثق بسبب الفشل بدل الضياع الصامت.
5. **إشعار عميل عربي** جاهز للإرسال عبر واتساب/SMS برقم مُطبّع.

## أمثلة
```bash
python3 examples/demo.py          # ديمو كامل: تسليم بعد فشل، تكرار يُتجاهل، تزوير يُرفض
python3 -m unittest discover -s tests -v   # 16 اختباراً
WEBHOOK_SECRET=change-me python3 src/server.py 8080
curl -X POST localhost:8080/webhook/orders -H "X-Signature: sha256=..." -d @examples/sample_webhook.json
curl localhost:8080/stats
```
نتيجة الديمو الفعلية: أول Webhook سُلّم في المحاولة الثانية بعد فشل محاكى، إعادة الإرسال أعادت `duplicate` دون تسليم ثانٍ، والتوقيع المزوّر أعاد `bad signature`.

## التقنيات
Python 3 قياسي فقط (بلا تبعيات) · HMAC-SHA256 · SQLite · Decimal · محرك مفصول عن النقل (يُركّب على Flask/FastAPI/Django أو خادم stdlib المرفق) · حقن التبعيات للاختبار دون شبكة.

## EN
Production-pattern order integration for Arabic stores: HMAC-signed webhooks, Arabic payload normalisation (Arabic-Indic digits, local→international phones, exact Decimal totals with mismatch rejection), SQLite idempotency so a resent webhook never delivers twice, exponential-backoff retries with a dead-letter ledger, and a ready-to-send Arabic customer notification. Pure Python stdlib, 16 passing tests, runnable demo and HTTP server included.

بناء: عبد العليم الرفيد — github.com/alrfide

---

## اطلب نظاماً مشابهاً لنشاطك

أبني مواقع وأنظمة عربية RTL للمطاعم والمتاجر والعيادات والمعاهد: صفحة طلب واتساب، منيو QR، حجز مواعيد، لوحة تحكم، أو شات بوت دعم — بتصميم بهوية نشاطك وتسليم سريع.

- واتساب: https://wa.me/967771796368
- ملفي وخدماتي على Contra: https://contra.com/abdulaleem_alrfide_gvhbctkn
