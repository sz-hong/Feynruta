# 題庫資料來源

題目是依下列資料重新編寫的，沒有抄錄試題或教科書文字。除了「季節與太陽」，其他主題包都還是 `draft`，**使用前請由任課教師審核**。

## 範圍與代碼

- 國家教育研究院，《十二年國民基本教育課程綱要 自然科學領域》：<https://www.naer.edu.tw/upload/1/16/doc/820/%E5%8D%81%E4%BA%8C%E5%B9%B4%E5%9C%8B%E6%B0%91%E5%9F%BA%E6%9C%AC%E6%95%99%E8%82%B2%E8%AA%B2%E7%A8%8B%E7%B6%B1%E8%A6%81%E5%9C%8B%E6%B0%91%E4%B8%AD%E5%B0%8F%E5%AD%B8%E6%9A%A8%E6%99%AE%E9%80%9A%E5%9E%8B%E9%AB%98%E7%B4%9A%E4%B8%AD%E7%AD%89%E6%A0%A1-%E8%87%AA%E7%84%B6%E7%A7%91%E5%AD%B8%E9%A0%98%E5%9F%9F.pdf>
- 國家教育研究院，《十二年國民基本教育課程綱要 社會領域》：<https://www.naer.edu.tw/upload/1/16/doc/819/%E5%8D%81%E4%BA%8C%E5%B9%B4%E5%9C%8B%E6%B0%91%E5%9F%BA%E6%9C%AC%E6%95%99%E8%82%B2%E8%AA%B2%E7%A8%8B%E7%B6%B1%E8%A6%81%E5%9C%8B%E6%B0%91%E4%B8%AD%E5%B0%8F%E5%AD%B8%E6%9A%A8%E6%99%AE%E9%80%9A%E5%9E%8B%E9%AB%98%E7%B4%9A%E4%B8%AD%E7%AD%89%E6%A0%A1-%E7%A4%BE%E6%9C%83%E9%A0%98%E5%9F%9F.pdf>
- 出題風格參考：國中教育會考 113 年自然科試題（<https://cap.rcpet.edu.tw/>）

每個概念的學習內容代碼寫在 JSON 的 `source`，都和課綱原文核對過。

## 另外查證的概念

80 個概念都上網查過主要事實。查證方式是比對搜尋結果的摘要，**大多沒有讀過原文**；只有光電效應、碳十四定年、鐵生鏽的質量變化、鋅銅電池的鹽橋這四處打開原文比對過，結果一致。每個概念只查最容易出錯的說法，不是每一題都有來源。

| 概念 | 來源 |
| --- | --- |
| 慣性、摩擦力的迷思 | 臺灣師範大學學位論文：[1](https://etds.lib.ntnu.edu.tw/thesis/detail/e2e43e628cc81fa02fe437d566876d8d)、[2](https://etds.lib.ntnu.edu.tw/thesis/detail/9a80c9dd0bfe3d9c42685c349c39ce39) |
| 化學平衡的迷思 | [臺灣師範大學科學教育中心](https://www.sec.ntnu.edu.tw/uploads/asset/data/6826ac900e0b30cbea8e8872/01-95104.pdf) |
| 清潔劑混用 | [衛生福利部](https://mohw.gov.tw/cp-4343-51863-1.html) |
| 失重 | [Science News Explores](https://www.snexplores.org/article/explainer-gravity-and-microgravity) |
| 光電效應 | [臺灣大學科學教育發展中心](https://case.ntu.edu.tw/scinarrator/wp-content/uploads/2015/05/2.開啟量子物理先端-光電效應2005.03.pdf) |
| 三相圖 | [Saylor, General Chemistry 11.7](https://saylordotorg.github.io/text_general-chemistry-principles-patterns-and-applications-v1.0/s15-07-phase-diagrams.html) |
| 界面活性劑 | [臺南一中〈生活化學〉](https://www.tnfsh.tn.edu.tw/df_ufiles/073/生活化學%20(1).pdf) |
| 臭氧層、酸雨 | [聯合國](https://www.un.org/zh/events/ozoneday/background.shtml)、[關鍵評論網](https://www.thenewslens.com/article/84473)、[美國 EPA](https://www.epa.gov/acid-rain/what-acid-rain) |
| 大航海時代 | [中央研究院](https://www.rchss.sinica.edu.tw/files_news/33-01-2021/2.pdf) |
| 清治、建省 | [新北市政府文化局](https://www.culture.ntpc.gov.tw/files/file_pool/1/0L194501903905324651/%E6%B8%85%E6%B3%95%E6%88%B0%E7%88%AD%E6%BB%AC%E5%B0%BE%E4%B9%8B%E5%BD%B9%E8%AA%BF%E6%9F%A5%E7%A0%94%E7%A9%B6%E8%A8%88%E7%95%AB%E3%80%90%E7%AC%AC%E4%B8%80%E6%9C%9F%E3%80%91%E6%88%90%E6%9E%9C%E5%A0%B1%E5%91%8A%E6%9B%B8.pdf) |
| 日治時期 | [臺灣新文化運動紀念館](https://tncmmm.gov.taipei/SiteMap.aspx)、[農業部](https://www.moa.gov.tw/ws.php?id=23720) |
| 二二八事件 | [風傳媒](https://www.storm.mg/lifestyle/5331117) |
| 晚清改革 | [中國文化研究院](https://chiculture.org.hk/en/node/1789) |
| 人口老化 | [聯合報（內政部統計）](https://udn.com/news/story/7266/9254576) |
| 水資源 | [水利署](https://eng.wra.gov.tw/cp.aspx?n=5155)、[綠色和平](https://www.greenpeace.org/taiwan/?p=23552) |
| 刑法責任年齡 | [法務部](https://www.moj.gov.tw/2204/2528/2547/2576/13815) |
| 成年年齡 | [內政部移民署](https://ifi.immigration.gov.tw/wSite/public/Attachment/f1673580306215.pdf) |
| 機會成本、比較利益 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/109/plans/19780/reviews/reflect-N.pdf) |
| 原住民族正名 | [高雄市政府原住民事務委員會](https://coia.kcg.gov.tw/admin/ct/news/20220728856180.pdf) |
| 民主化 | [中央研究院社會學研究所](https://www.ios.sinica.edu.tw/people/personal/fcwang/fcwang2008-1.pdf) |
| 明治維新 | [nippon.com](https://www.nippon.com/hk/japan-topics/b06902/) |
| 聖嬰現象 | [中央氣象署](https://www.cwa.gov.tw/Data/service/Newsbb/CH/Newsbb_20261118172355.pdf) |
| 人口轉型 | [國家發展委員會](https://ebp.ndc.gov.tw/wp-content/uploads/2023/01/議題觀測-我國最新人口趨勢與展望-廖育嶒.pdf) |
| 倒閣與解散國會 | [數位時代](https://www.bnext.com.tw/article/83001/no-confidence-vote-2025) |
| 比例原則 | [司法院憲法法庭](https://cons.judicial.gov.tw/download/download.aspx?id=486804) |
| 靜電 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/110/plans/35480/reviews/課程資料.pdf) |
| 電流與電阻 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/112/plans/63732/reviews/課程資料.pdf) |
| 電流磁效應 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/109/plans/23111/reviews/127979) |
| 電磁感應 | [關鍵評論網（發電與輸電）](https://www.thenewslens.com/article/119785) |
| 作用力與反作用力 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/111/plans/48736/reviews/課程資料.pdf) |
| 浮力 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/113/plans/108188/reviews/課程資料.pdf) |
| 溫度與熱 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/112/plans/72735/reviews/課程資料.pdf) |
| 比熱、海陸風 | [美國 USGS](https://usgs.gov/special-topics/water-science-school/science/specific-heat-capacity-and-water)、[NOAA](https://www.noaa.gov/jetstream/ocean/sea-breeze) |
| 熱的傳播 | [食力](https://www.foodnext.net/column/columnist/paper/4111142113) |
| 能量守恆 | [臺灣師範大學物理系講義](https://phy.ntnu.edu.tw/~chchang/Notes25%20GR/3-3-Energy.pdf) |
| 物質三態的迷思 | [臺灣師範大學學位論文](https://etds.lib.ntnu.edu.tw/thesis/detail/cc93304742f95dddfb18a6ba437aa0d4)、[英國皇家化學學會](https://edu.rsc.org/changes-of-state/students-ideas-about-changes-of-state-beyond-appearances/4017768.article) |
| 純物質與混合物 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/109/plans/21978/reviews/reflect-N.pdf) |
| 原子結構 | [臺灣師範大學物理系講義](https://home.phy.ntnu.edu.tw/~ccchen/phy1/ch2.pdf) |
| 週期表、氬氣燈泡 | [臺灣大學普通化學實驗](https://teaching.ch.ntu.edu.tw/gclab/wp-content/uploads/A11-週期表.pdf)、[美國 Los Alamos 國家實驗室](https://periodic.lanl.gov/18.shtml) |
| 質量守恆 | [臺北市教學資源（興福國中理化）](https://tmrc.tiec.tp.edu.tw/resfle/upload/RSR201003041136493HT/FLE20100304120155LIH.doc)、[臺中市國中理化試題](https://ckjh.tc.edu.tw/var/file/147/1147/img/375499361.pdf) |
| 氧化還原、鎂與二氧化碳 | [Popular Science〈Let Burning Metals Lie〉](https://www.popsci.com/diy/article/2008-06/let-burning-metals-lie/) |
| 聲音三要素 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/114/plans/119425/reviews/課程資料.pdf) |
| 視深 | [臺灣師範大學科學教育中心](https://www.sec.ntnu.edu.tw/uploads/asset/data/62564113381784d09345bd8b/04-03%E8%A6%96%E6%B7%B1.pdf) |
| 遮住一半透鏡 | [美國科羅拉多大學](https://physicslabs.colorado.edu/demos/optics/geometrical-optics/thin-lens/convex-lens/)、[普渡大學物理示範](https://www.physics.purdue.edu/demos/display_page.php?item=7A-34) |
| 色光與三原色 | [香港天文台](https://www.hko.gov.hk/tc/education/earth-science/optical-phenomena/00355-what-are-primary-colours.html)、[臺灣師範大學物理系](https://phy.ntnu.edu.tw/~wdchen/doc/new/92models/model45-6.doc) |
| 匯率 | [關鍵評論網](https://www.thenewslens.com/article/255110)、[聯合報](https://udn.com/news/story/7239/9618764) |
| 聯合行為 | [臺北高等行政法院判決](https://judgment.judicial.gov.tw/FILES/TPBA/112%2c%e8%a8%b4%2c426%2c20251231%2c1.pdf)、[臺北市法規查詢系統（公平交易法）](https://laws.gov.taipei/law/File/0000157750) |
| 行政院院長任命、監察權 | [司法院憲法法庭](https://cons.judicial.gov.tw/download/download.aspx?id=423631) |
| 法律名稱、憲法審查 | [《中央法規標準法》](https://laws.gov.taipei/law/LawSearch/LawArticleContent/FL000792)、[《憲法訴訟法》](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=a0030159) |
| 北回歸線 | [農業部](https://www.moa.gov.tw/ws.php?id=2507782) |
| 臺灣海岸 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/112/plans/69530/reviews/課程資料.pdf) |
| 油棕與霾害 | [關鍵評論網](https://www.thenewslens.com/article/270595) |
| 穆斯林人口、薩赫爾沙漠化 | [Pew Research Center](https://www.pewresearch.org/religion/2025/06/09/muslim-population-change/)、[EBSCO](https://www.ebsco.com/research-starters/earth-and-atmospheric-sciences/sahel-drought) |
| 歐元使用國 | [歐盟官方網站](https://european-union.europa.eu/institutions-law-budget/euro/countries-using-euro_en) |
| 雨林土壤 | [亞馬孫高塔觀測站（ATTO）](https://www.attoproject.org/highly-productive-ecosystems-on-nutrient-depleted-soils/) |
| 郡縣與科舉 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/111/plans/48669/reviews/課程資料.pdf) |
| 五四運動 | [風傳媒](https://www.storm.mg/article/1246256)、[中國文化研究院](https://chiculture.org.hk/en/photo-story/1560) |
| 韓戰與美臺關係 | [美國在台協會年表](https://web-archive-2017.ait.org.tw/zh/uschina-chronology-1950.html)、[政治大學學位論文](https://ah.lib.nccu.edu.tw/bitstream/140.119/59716/1/800401.pdf) |
| 文藝復興與宗教改革 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/110/plans/31505/reviews/課程資料.pdf) |
| 法國大革命與啟蒙 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/111/plans/43963/reviews/課程資料.pdf) |
| 工業革命 | [World History Encyclopedia](https://www.worldhistory.org/trans/zh/2-2226/)、[臺北市教學資源](https://tmrc.tiec.tp.edu.tw/resfle/upload/RSR20180409164509IIA/工業革命%28Industrial%20Revolution%29.pdf) |
| 一戰起因、納粹掌權 | [美國大屠殺紀念博物館](https://encyclopedia.ushmm.org/content/en/article/the-nazi-rise-to-power) |
| 鋅銅電池與鹽橋 | [彰化縣公開授課教材](https://www.openclass.chc.edu.tw/years/113/plans/91749/reviews/課程資料.pdf)、[臺灣大學科學教育發展中心](https://case.ntu.edu.tw/CASTUDIO/Files/speech/Ref/CS0099S1B02_11.pdf) |
| 純水 pH 與溫度 | [LibreTexts](https://chem.libretexts.org/Bookshelves/Physical_and_Theoretical_Chemistry_Textbook_Maps/Supplemental_Modules_%28Physical_and_Theoretical_Chemistry%29/Acids_and_Bases/Acids_and_Bases_in_Aqueous_Solutions/The_pH_Scale/Temperature_Dependence_of_the_pH_of_pure_Water) |
| 原子說、碳十四 | [臺灣大學科學教育發展中心](https://case.ntu.edu.tw/CASTUDIO/Files/speech/Ref/CS0099S1B02_19.pdf)、[香港天文台](https://www.hko.gov.hk/tc/education/radiation/ionizing-radiation/00291-halflife.html) |
| 固體的鍵結 | [BCcampus〈Introductory Chemistry〉](https://opentextbc.ca/introductorychemistryclone/chapter/solids/) |
| 淨水流程 | [食力](https://www.foodnext.net/issue/paper/4593787573)、[臺灣大學環安衛中心](https://esh.ntu.edu.tw/epc/doc/team4/%E6%A0%A1%E5%9C%92%E7%94%A8%E6%B0%B4%E7%B6%AD%E8%AD%B7%E7%AE%A1%E7%90%86%E6%89%8B%E5%86%8A.pdf) |
| 伽利略斜面 | [臺灣師範大學物理系姚珩〈伽利略〉](https://phy.ntnu.edu.tw/~yao/Galileo-1.pdf) |
| 克卜勒定律、近日點 | [臺灣師範大學物理系姚珩〈克卜勒〉](https://phy.ntnu.edu.tw/~yao/kepler-revisit.pdf)、[EarthSky](https://earthsky.org/astronomy-essentials/earth-comes-closest-to-sun-every-year-in-early-january/) |
| 四種基本交互作用 | [南臺科技大學通識教材](https://genedu.stust.edu.tw/Sysid/genedu/621GEP/GEP07/gep0761_04.pdf) |
| 光的波動說、水中光速 | [美國物理學會](https://aps.org/publications/apsnews/200805/physicshistory.cfm)、[聖安德魯斯大學數學史](https://mathshistory.st-andrews.ac.uk/Biographies/Foucault/) |
| 電磁波譜、紫外線與 DNA | [NASA](https://science.nasa.gov/ems)、[深圳大學醫學部綜述](https://med.szu.edu.cn/kxyj/gjqk/latestarticles/content_4761) |
| 都卜勒超音波 | [Mayo Clinic](https://www.mayoclinic.org/zh-hans/doppler-ultrasound/expert-answers/faq-20058452) |
| 價格上限 | [基隆市中山高中公民試題詳解](https://csjh.kl.edu.tw/books/file/193/109-2-1%E9%AB%98%E4%BA%8C%E6%84%9B%E5%85%AC%E6%B0%91_%E6%95%99%E5%B8%AB%E5%8D%B7.doc) |
| 外部性與公共財 | [臺灣大學高中微課程](https://homepage.ntu.edu.tw/~josephw/HighSchoolMiniCourse_2_week4_Fan_BK-E-externality.pdf) |
| 中地理論、仕紳化 | [地理種子教師團隊講義](https://resource.learnmode.net/upload/flip/book/71/71b9e36fc8e1d553/07572f07719c.pdf)、[Frontiers 期刊論文](https://www.frontiersin.org/journals/environmental-science/articles/10.3389/fenvs.2022.992092/epub) |
| 世界體系 | [SAGE〈Encyclopedia of Human Geography〉](https://sk.sagepub.com/ency/edvol/embed/humangeography/chpt/world-systems-theory) |
| 盧梭、貝佛里奇報告 | [宜蘭大學通識教育中心](https://gec.niu.edu.tw/var/file/51/1051/img/128677702.pdf)、[英國國家檔案館](https://blog.nationalarchives.gov.uk/beveridge-report-foundations-welfare-state) |

## 沒有找到直接來源的細節

下列內容是一般學科知識，搜尋時沒有找到直接寫明的來源，審核時請優先看：

- **理化**：油罐車接地、悠遊卡感應、高山上包裝鼓起、鈉保存在石油中、放射性碘檢查、馬克士威與赫茲的貢獻、接觸力的本質是電磁力
- **歷史**：魯迅《狂人日記》、大躍進、美援麵粉袋、經濟特區、羅斯福新政、沃斯通克拉夫特、《世界人權宣言》的背景
- **地理**：山地與丘陵的面積比例、沖積扇、綠色革命、塔爾沙漠、魯爾區、挪威峽灣、印加帝國、非洲國界、時空壓縮、全球在地化、微笑曲線
- **公民**：貨幣的三種功能、自來水的自然獨占、考試院職權、聲請憲法審查前要用盡救濟途徑
