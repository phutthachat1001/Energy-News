# -*- coding: utf-8 -*-
"""


📋 OVERVIEW:
    ไฟล์นี้เป็น Entry Point หลักของระบบ ทำหน้าที่ประสานงานทุก Component
    
🎯 MAIN RESPONSIBILITIES:
    1. ตรวจสอบ Configuration (API Keys, Settings)
    2. ตรวจสอบราคา WTI และส่ง Price Alert (ถ้าเข้าเงื่อนไข)
    3. ดึงและกรองข่าวพลังงานจาก RSS feeds
    4. แยกข่าวเป็น 2 กลุ่ม: ข่าวประเทศเฉพาะ vs ข่าวระดับโลก
    5. ส่งข่าวผ่าน LINE Messaging API
    6. ส่งข้อมูล WTI Futures 12 เดือน
    7. บันทึก URLs ข่าวที่ส่งแล้ว (ป้องกันส่งซ้ำ)

🔄 WORKFLOW:
    Check Config → WTI Alert → Fetch News → Filter News → 
    Send Country News → Send International News → Send WTI Data → Save Links

⚙️ FILTERING MODES:
    - "keyword"    : กรองด้วย keyword (เร็ว, ไม่เสีย API)
    - "llm"        : กรองด้วย LLM (แม่นยำ, ใช้ API)
    - "semantic"   : กรองด้วย semantic similarity (offline, ต้อง download model)
    - "llm+keyword": LLM เป็นหลัก, keyword เป็น fallback
    - "semantic+keyword": Semantic เป็นหลัก, keyword เป็น fallback
    - "auto"       : เลือกอัตโนมัติ (แนะนำ)

📝 CONFIGURATION:
    ตั้งค่าผ่าน Environment Variables (ดูใน config/settings.py)
================================================================================
"""

import os

# ================================================================================
# IMPORTS: Configuration Settings
# ================================================================================
from config.settings import (
    LINE_CHANNEL_ACCESS_TOKEN,  # LINE Bot Access Token (จำเป็น)
    EIA_API_KEY,                # EIA API Key สำหรับดึงข้อมูล WTI (จำเป็น)
    GROQ_API_KEY,               # Groq API Key สำหรับ LLM Filter (ถ้าใช้ LLM mode)
    WINDOW_HOURS,               # ⭐ ช่วงเวลาข่าว (default: 48 ชั่วโมง)
    DRY_RUN                     # ⭐ โหมดทดสอบ (True = ไม่ส่งข้อความจริง)
)

# ================================================================================
# IMPORTS: Core Services
# ================================================================================
from services.news_processor import NewsProcessor      # ดึงและกรองข่าว
from services.wti_fetcher import WTIFuturesFetcher    # ดึงข้อมูล WTI Futures
from services.line_sender import LineSender           # ส่งข้อความผ่าน LINE

# ================================================================================
# IMPORTS: Message Builders
# ================================================================================
from builders.news_message import NewsMessageBuilder  # สร้าง LINE Flex Message สำหรับข่าว
from builders.wti_message import WTIMessageBuilder    # สร้าง LINE Flex Message สำหรับ WTI
from builders.alert_message import WTIPriceAlert      # สร้าง LINE Flex Message สำหรับ Alert
from builders.alert_config import AlertConfig         # จัดการ WTI Price Alert Configuration

# ================================================================================
# IMPORTS: Utilities
# ================================================================================
from utils.storage import append_sent_link            # บันทึก URLs ข่าวที่ส่งแล้ว


def main():
    """
    ================================================================================
    MAIN FUNCTION: Entry Point ของระบบ
    ================================================================================
    
    🎯 FUNCTION OVERVIEW:
        ฟังก์ชันหลักที่ควบคุมการทำงานทั้งหมดของระบบใน 1 รอบ
        
    🔄 EXECUTION FLOW:
        1. Validate Configuration
        2. Check WTI Price → Send Alert (if needed)
        3. Fetch & Filter News
        4. Separate News by Type (Country vs International)
        5. Send Country-Specific News
        6. Send International News
        7. Send WTI Futures Data
        8. Save Sent URLs
        9. Print Summary
    
    ⚠️ ERROR HANDLING:
        - ถ้าขาด API Keys → Return ทันที (Fail Fast)
        - ถ้า WTI Alert ล้มเหลว → Continue (ไม่หยุดระบบ)
        - ถ้าส่ง LINE ล้มเหลว → Log error และ Continue
    
    📊 RETURN:
        None (แต่ print สรุปผลการทำงาน)
    ================================================================================
    """
    
    # ============================================================================
    # SECTION 1: SYSTEM INITIALIZATION
    # ============================================================================
    print("="*70)
    print("ระบบติดตามข่าวพลังงาน + WTI Futures + Dynamic Price Alert")
    print("="*70)
    
    # ----------------------------------------------------------------------------
    # 1.1 Validate Required Configuration
    # ----------------------------------------------------------------------------
    # ตรวจสอบว่ามี LINE Access Token หรือไม่
    if not LINE_CHANNEL_ACCESS_TOKEN:
        print("[ERROR] LINE_CHANNEL_ACCESS_TOKEN is required")
        print("        กรุณาตั้งค่า Environment Variable: LINE_CHANNEL_ACCESS_TOKEN")
        return  # ⚠️ หยุดระบบทันที (ไม่มี LINE Token = ส่งข้อความไม่ได้)
    
    # ตรวจสอบว่ามี EIA API Key หรือไม่
    if not EIA_API_KEY:
        print("[ERROR] EIA_API_KEY is required")
        print("        Get one from: https://www.eia.gov/opendata/")
        return  # ⚠️ หยุดระบบทันที (ไม่มี EIA Key = ดึงข้อมูล WTI ไม่ได้)
    
    # ----------------------------------------------------------------------------
    # 1.2 Load Alert Configuration
    # ----------------------------------------------------------------------------
    # โหลดการตั้งค่า WTI Price Alert จาก config/alert_settings.json
    # AlertConfig จัดการ:
    #   - Threshold ราคา (เช่น $61.00)
    #   - Cooldown period (เช่น 24 ชั่วโมง)
    #   - Alert history (ส่งไปแล้วเมื่อไหร่)
    alert_config = AlertConfig()
    
    # ----------------------------------------------------------------------------
    # 1.3 Set Filtering Mode
    # ----------------------------------------------------------------------------
    # ⭐ CONFIGURABLE: เปลี่ยนโหมดการกรองข่าวได้ที่นี่
    # ตัวเลือก:
    #   - "keyword"          : เร็วที่สุด, ไม่เสีย API, แม่นยำปานกลาง (~70-80%)
    #   - "llm"              : แม่นยำสูง (~95%), เสีย API, ช้ากว่า
    #   - "semantic"         : ไม่เสีย API, แม่นยำดี (~85-90%), ต้อง download model
    #   - "llm+keyword"      : แนะนำ! LLM + Keyword fallback
    #   - "semantic+keyword" : Semantic + Keyword fallback
    #   - "auto"             : ระบบเลือกเองตาม API Key ที่มี
    filtering_mode = os.getenv("FILTERING_MODE", "auto")
    
    # แสดง Configuration Summary
    print(f"\n[CONFIG] Filtering Mode: {filtering_mode}")
    print(f"[CONFIG] Time window: {WINDOW_HOURS} hours")  # ⭐ ช่วงเวลาข่าว (default: 48h)
    print(f"[CONFIG] Dry run: {'Yes' if DRY_RUN else 'No'}")  # ⭐ โหมดทดสอบ
    print(f"\n{alert_config.get_alert_summary()}")
    
    # ----------------------------------------------------------------------------
    # 1.4 Initialize News Processor
    # ----------------------------------------------------------------------------
    # NewsProcessor เป็นตัวหลักที่:
    #   1. ดึงข่าวจาก RSS feeds
    #   2. กรองข่าวด้วย keyword/LLM/semantic
    #   3. ตรวจจับประเทศ
    #   4. ลบข่าวซ้ำ (deduplication)
    
    # ตัดสินใจว่าจะใช้ LLM filter หรือไม่
    # Logic: ถ้า mode เป็น "auto", "llm", หรือ "llm+keyword" และมี GROQ_API_KEY → ใช้ LLM
    use_llm = filtering_mode in ["auto", "llm", "llm+keyword"] and GROQ_API_KEY
    
    processor = NewsProcessor(use_llm_filter=use_llm)
    
    # ----------------------------------------------------------------------------
    # 1.5 Initialize LINE Sender
    # ----------------------------------------------------------------------------
    # LineSender ทำหน้าที่ส่งข้อความผ่าน LINE Messaging API
    line_sender = LineSender(LINE_CHANNEL_ACCESS_TOKEN)
    
    
    # ============================================================================
    # SECTION 2: WTI PRICE ALERT CHECK
    # ============================================================================
    print("\n" + "="*70)
    print("[STEP 1] WTI Price Alert Check")
    print("="*70)
    
    # เริ่มต้นด้วย flags
    wti_alert_sent = False  # Flag: ส่ง alert หรือยัง
    wti_data = None         # เก็บข้อมูล WTI (ใช้ซ้ำใน STEP 5)
    
    try:
        # ------------------------------------------------------------------------
        # 2.1 Fetch Current WTI Price
        # ------------------------------------------------------------------------
        # WTIFuturesFetcher ดึงข้อมูลจาก:
        #   1. Yahoo Finance (NYMEX) - ราคา real-time
        #   2. EIA API - ราคา spot (fallback)
        wti_fetcher = WTIFuturesFetcher(api_key=EIA_API_KEY)
        wti_data = wti_fetcher.get_current_and_futures()
        current_price = wti_data.get("current", {}).get("current_price", 0)
        
        print(f"[WTI] ราคาปัจจุบัน: ${current_price:.2f}/barrel")
        
        # ------------------------------------------------------------------------
        # 2.2 Check Alert Conditions
        # ------------------------------------------------------------------------
        # alert_config.should_send_alert() ตรวจสอบ:
        #   1. ราคาต่ำกว่า/สูงกว่า threshold หรือไม่
        #   2. ส่งไปแล้วใน cooldown period หรือยัง
        #   3. Alert enabled หรือไม่
        #
        # Return:
        #   should_send: bool - ควรส่ง alert หรือไม่
        #   triggered_alert: dict - alert config ที่ triggered
        #   reason: str - เหตุผล
        should_send, triggered_alert, reason = alert_config.should_send_alert(current_price)
        
        # ------------------------------------------------------------------------
        # 2.3 Send Alert (if needed)
        # ------------------------------------------------------------------------
        if should_send:
            print(f"[ALERT] {triggered_alert['emoji']} {triggered_alert['name']} triggered!")
            print(f"[ALERT] Reason: {reason}")
            
            # สร้าง LINE Flex Message สำหรับ Alert
            # WTIPriceAlert.create_alert_message() สร้างข้อความแจ้งเตือนที่สวยงาม
            alert_message = WTIPriceAlert.create_alert_message(wti_data, triggered_alert)
            
            # ส่งข้อความผ่าน LINE
            if line_sender.send_message(alert_message):
                wti_alert_sent = True
                
                # บันทึกว่าส่ง alert ไปแล้ว (เพื่อ cooldown)
                alert_config.record_alert_sent(triggered_alert["name"], current_price)
                print(f"[ALERT] ✓ ส่งการแจ้งเตือนสำเร็จ")
            else:
                print("[ALERT] ✗ ส่งการแจ้งเตือนไม่สำเร็จ")
        else:
            print(f"[ALERT] ✓ ราคาปกติ - {reason}")
    
    except Exception as e:
        # ⚠️ ถ้า WTI Alert ล้มเหลว → ไม่หยุดระบบ
        print(f"[ALERT] ✗ ตรวจสอบราคาไม่สำเร็จ: {str(e)}")
    
    
    # ============================================================================
    # SECTION 3: NEWS FETCHING & FILTERING
    # ============================================================================
    print("\n" + "="*70)
    print("[STEP 2] Fetch and Filter News")
    print("="*70)
    
    # ----------------------------------------------------------------------------
    # 3.1 Fetch and Filter News
    # ----------------------------------------------------------------------------
    # processor.fetch_and_filter_news() ทำงาน:
    #   1. วน loop ผ่าน RSS feeds ทั้งหมด (ดูใน data/feeds.py)
    #   2. Parse RSS entries
    #   3. กรองด้วย keyword filter
    #   4. กรองด้วย LLM filter (ถ้าเปิดใช้)
    #   5. ตรวจจับประเทศ
    #   6. ลบข่าวซ้ำ (deduplication)
    #   7. Return list ของข่าวที่ผ่านการกรอง
    #
    # Return:
    #   List[Dict]: ข่าวที่ผ่านการกรอง
    #   Dict format: {
    #       'title': str,
    #       'url': str,
    #       'canon_url': str,
    #       'summary': str,
    #       'country': str,
    #       'published_dt': datetime,
    #       'feed': str,
    #       'source_name': str,
    #       'llm_summary': str (optional)
    #   }
    news_items = processor.fetch_and_filter_news()
    
    # ----------------------------------------------------------------------------
    # 3.2 Show Filter Statistics
    # ----------------------------------------------------------------------------
    print(f"\n[STATS] Filter Statistics:")
    total = processor.filter_stats['total_processed']
    passed = processor.filter_stats['filtered_by']['passed']
    print(f"  Total processed: {total}")
    print(f"  Passed: {passed} ({passed/total*100:.1f}%)" if total > 0 else "  Passed: 0")
    
    # ----------------------------------------------------------------------------
    # 3.3 Separate News by Type
    # ----------------------------------------------------------------------------
    # แยกข่าวเป็น 2 กลุ่ม:
    #   1. country_news: ข่าวประเทศเฉพาะ (Thailand, Vietnam, Malaysia, etc.)
    #   2. international_news: ข่าวระดับโลก (International)
    #
    # เหตุผล: ส่ง carousel แยกกัน เพื่อไม่ให้ปนกัน
    country_news = []
    international_news = []
    
    for item in news_items:
        country = item.get('country', '')
        if country == 'International':
            international_news.append(item)
        elif country:
            country_news.append(item)
    
    print(f"\n[3] แยกข่าวตามประเภท:")
    print(f"   - ข่าวประเทศเฉพาะ: {len(country_news)} ข่าว")
    print(f"   - ข่าวระดับโลก: {len(international_news)} ข่าว")
    
    
    # ============================================================================
    # SECTION 4: MESSAGE SENDING
    # ============================================================================
    
    # นับจำนวนข้อความที่ส่ง (เพื่อสรุปผลท้าย)
    success_count = 1 if wti_alert_sent else 0  # เริ่มจาก WTI Alert
    total_messages = 1 if wti_alert_sent else 0
    
    # ----------------------------------------------------------------------------
    # 4.1 Send Country-Specific News
    # ----------------------------------------------------------------------------
    if country_news:
        print("\n" + "="*70)
        print("[STEP 3] Send Country-Specific News")
        print("="*70)
        
        # สร้าง LINE Carousel Message
        # NewsMessageBuilder.create_carousel_message() สร้าง:
        #   - Carousel ที่มี bubbles สูงสุด BUBBLES_PER_CAROUSEL (default: 10)
        #   - แต่ละ bubble แสดงข่าว 1 ข่าว
        #   - มีปุ่ม "อ่านข่าวเต็ม"
        country_message = NewsMessageBuilder.create_carousel_message(country_news)
        
        if country_message:
            total_messages += 1
            if line_sender.send_message(country_message):
                success_count += 1
                print(f"   ✓ ส่งข่าวประเทศเฉพาะสำเร็จ ({len(country_news)} ข่าว)")
    
    # ----------------------------------------------------------------------------
    # 4.2 Send International News
    # ----------------------------------------------------------------------------
    if international_news:
        print("\n" + "="*70)
        print("[STEP 4] Send International News")
        print("="*70)
        
        # สร้าง LINE Carousel Message (เหมือน country_news)
        intl_message = NewsMessageBuilder.create_carousel_message(international_news)
        
        if intl_message:
            total_messages += 1
            if line_sender.send_message(intl_message):
                success_count += 1
                print(f"   ✓ ส่งข่าวระดับโลกสำเร็จ ({len(international_news)} ข่าว)")
    
    # ----------------------------------------------------------------------------
    # 4.3 Send WTI Futures Data
    # ----------------------------------------------------------------------------
    print("\n" + "="*70)
    print("[STEP 5] Send WTI Futures Data")
    print("="*70)
    
    try:
        # ถ้ายังไม่มีข้อมูล WTI (ไม่ได้ดึงใน STEP 1) → ดึงใหม่
        if not wti_data:
            wti_fetcher = WTIFuturesFetcher(api_key=EIA_API_KEY)
            wti_data = wti_fetcher.get_current_and_futures()
        
        # สร้าง LINE Flex Message แสดง WTI Futures 12 เดือน
        # WTIMessageBuilder.create_wti_futures_message() สร้าง:
        #   - ราคา current month
        #   - ตาราง 12 เดือนข้างหน้า
        #   - แสดงแหล่งข้อมูล (Yahoo Finance / EIA)
        wti_message = WTIMessageBuilder.create_wti_futures_message(wti_data)
        
        total_messages += 1
        if line_sender.send_message(wti_message):
            success_count += 1
            print("   ✓ ส่ง WTI Futures สำเร็จ")
    
    except Exception as e:
        print(f"   ✗ WTI ERROR: {str(e)}")
    
    
    # ============================================================================
    # SECTION 5: SAVE SENT LINKS (Deduplication)
    # ============================================================================
    if (country_news or international_news) and not DRY_RUN:
        print("\n" + "="*70)
        print("[STEP 6] Save Sent Links")
        print("="*70)
        
        # บันทึก URLs ข่าวที่ส่งแล้ว
        # เหตุผล: ป้องกันส่งข่าวเดิมซ้ำในรอบถัดไป
        # ไฟล์จะถูกบันทึกใน: sent_links/YYYY-MM-DD.txt
        all_sent_news = country_news + international_news
        for item in all_sent_news:
            append_sent_link(item.get('canon_url') or item.get('url'))
        print(f"   ✓ บันทึก {len(all_sent_news)} URLs")
    
    
    # ============================================================================
    # SECTION 6: EXECUTION SUMMARY
    # ============================================================================
    print("\n" + "="*70)
    print("EXECUTION SUMMARY")
    print("="*70)
    print(f"Messages sent: {success_count}/{total_messages}")
    
    # แสดงสถานะ WTI Alert
    if wti_alert_sent:
        print(f"  ⚠️  WTI Price Alert: SENT")
    
    # แสดงจำนวนข่าวแต่ละประเภท
    print(f"  📰 Country News: {len(country_news)} articles")
    print(f"  🌍 International News: {len(international_news)} articles")
    print(f"  📊 WTI Futures: 12 months")
    print(f"  🔍 Filter Mode: {filtering_mode}")
    
    # แสดงตัวอย่างข่าว 3 ข่าวแรก
    if country_news or international_news:
        print(f"\n  Top 3 Headlines:")
        all_news = (country_news + international_news)[:3]  # ⭐ จำนวนข่าวที่แสดง (default: 3)
        for i, item in enumerate(all_news, 1):
            print(f"    {i}. {item['title'][:65]}...")
            print(f"       [{item['country']}]")
    
    print("="*70)
    print("✅ DONE")
    print("="*70)


# ================================================================================
# PROGRAM ENTRY POINT
# ================================================================================
if __name__ == "__main__":
    """
    Entry point เมื่อรันไฟล์นี้โดยตรง
    
    การรัน:
        python main.py
    
    หรือผ่าน GitHub Actions:
        - daily_news_bot.yml: รันทุกวัน 06:00 Bangkok time
        - wti_price_alert.yml: รันทุก 4 ชั่วโมง
    """
    main()
