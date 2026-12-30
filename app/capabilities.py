"""能力包库：开源技能目录、自动匹配、按需安装、赋予岗位。

三档：knowledge 知识型（方法/模板内置即用）、tool 工具型（pip 一键装到
隔离目录，装前明示来源/体积/许可证，装完样品测试）、heavy 重型
（大软件给官方下载引导，不硬塞进包）。安装状态真实检测，不假装已装。
clean-room：只登记来源与用法要点，不复制外部指令文件。
"""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import security as security_mod
from .errors import ValidationError

VERIFIED = "2026-12-29"
CATEGORIES = [
    ("docs", "公司文件 · 招投标方案"), ("procurement", "采购比价"),
    ("electrical", "电气图纸"), ("mechanical", "机械 CAD / 3D"),
    ("electronics", "电子电气 · PCB"), ("mcu", "单片机软硬件"),
    ("plc", "PLC / CODESYS"), ("protocols", "工业通讯协议"),
    ("software", "软件制作（电脑/手机）"), ("video", "视频制作"),
    ("office", "通用办公（文件/搜索/数据）"),
    ("accounting", "会计财务"), ("admin", "行政办公"),
    ("hr", "人事管理"), ("engineering", "工程项目"),
    ("legal", "法律合规（不替代律师）"), ("sales", "销售管理"),
]

def _p(id, name, cat, tier, solves, roles, url, license_, install,
       size, risk, keywords, usage, deliverables, checklist,
       pip=None, import_name=None, command=None, knowledge=None,
       pitfalls=None):
    # 岗位技能五部分全面化：专业知识/工具技能/交付模板/质量清单/防坑
    five = {
        "professional_knowledge": knowledge or [solves] + list(usage),
        "tool_skills": list(usage),
        "deliverable_template": list(deliverables),
        "quality_checklist": list(checklist),
        "pitfalls": pitfalls or [risk, "未核对许可证与来源就对外分发",
                                 "没样品测试就报已装好/能用"],
    }
    return dict(id=id, name=name, category=cat, tier=tier, solves=solves,
                roles=roles, source_url=url, license=license_,
                install=install, size=size, risk=risk, keywords=keywords,
                usage=usage, deliverables=deliverables, checklist=checklist,
                skill_five=five,
                pip=pip, import_name=import_name, command=command,
                verified_at=VERIFIED, builtin=True)

CATALOG = [
 # 文档招投标
 _p("tender-kit","招投标文件编制包","docs","knowledge","招标文件拆解、响应矩阵、偏离表、资质清单与投标文件组卷方法",
    ["制作","审查","研究"],"https://github.com/elapouya/python-docx-template","方法内置（clean-room）","内置即用","—",
    "投标合规与废标条款须人工复核","招投标 投标 招标 标书 响应 偏离 资质 采购文件",
    ["先拆招标文件：资格/技术/商务/评分/废标条款五张表","响应矩阵逐条对应页码，偏离表如实填写"],
    ["投标文件","响应矩阵","偏离表"],["废标条款逐条核对","签章与密封要求","报价大小写一致"]),
 _p("docx-template","Word 模板生成（python-docx）","docs","tool","用模板批量生成方案/合同/报告 docx，样式统一",
    ["制作"],"https://github.com/python-openxml/python-docx","MIT","pip 安装 python-docx docxtpl","约 5MB",
    "复杂版式需模板先行调好","方案 文档 word 报告 合同 编写 生成",
    ["模板占位符填充","标题/表格样式统一"],["docx 方案/报告"],["目录页码","图表编号","页眉页脚"],
    pip=["python-docx==1.1.2","docxtpl==0.18.0"],import_name="docx"),
 _p("pdf-toolkit","PDF 处理（pypdf，随包内置）","docs","tool","PDF 文本提取、拆分合并、页码引用；随软件内置不用装",
    ["制作","研究"],"https://github.com/py-pdf/pypdf","BSD-3-Clause（随包内置，许可证见 THIRD_PARTY_NOTICES）",
    "随包内置 pypdf 7.4.2","约 0.4MB","扫描件无文本层需 OCR；加密 PDF 需密码","pdf 拆分 合并 提取 标书文件 pypdf",
    ["提取文本与页码引用","批量拆分合并"],["处理后 PDF"],["页数核对","文字可检索"],
    pip=["pypdf==7.4.2"],import_name="pypdf"),
 _p("pptx-toolkit","PPT 生成（python-pptx）","docs","tool","生成可编辑 .pptx：方案汇报、产品介绍、投标述标",
    ["制作"],"https://github.com/scanny/python-pptx","MIT（依赖 lxml BSD、Pillow HPND，隔离安装）",
    "pip 安装 python-pptx","约 15MB（含依赖）","复杂动画不支持；字体溢出需检查","ppt 汇报 述标 方案演示 幻灯片 pptx",
    ["母版版式统一","图表与表格原生可编辑"],[".pptx 汇报文件"],["溢出检查","页码目录"],
    pip=["python-pptx==1.0.2"],import_name="pptx"),
 _p("xlsx-toolkit","Excel 台账（openpyxl，随包内置）","docs","tool","读写 .xlsx 台账/报表，异常标黄；随软件内置不用装",
    ["制作","审查"],"https://foss.heptapod.net/openpyxl/openpyxl","MIT（随包内置 openpyxl 3.1.5，许可证见 THIRD_PARTY_NOTICES）",
    "随包内置 openpyxl","约 0.3MB","公式只写不算值，打开后由 Excel 计算","excel 台账 表格 报表 xlsx openpyxl",
    ["中文表头与汇总","异常行标黄"],[".xlsx 台账"],["金额勾稽","表头口径"],
    pip=["openpyxl==3.1.5"],import_name="openpyxl"),
 _p("rapidocr","本地 OCR（RapidOCR）","docs","tool","扫描件/图片票据本地识别，不上传",
    ["研究","制作"],"https://github.com/RapidAI/RapidOCR","Apache-2.0","pip 安装 rapidocr-onnxruntime","约 60MB",
    "手写体识别率低需人工复核","ocr 扫描 识别 票据 图片文字",
    ["本地识别+置信度标注"],["结构化数据"],["低置信字段标黄复核"],
    pip=["rapidocr-onnxruntime==1.4.4"],import_name="rapidocr_onnxruntime"),
 _p("reportlab","PDF 报表生成（ReportLab）","docs","tool","程序化生成带表格图表的 PDF 报告",
    ["制作"],"https://www.reportlab.com/","BSD-3-Clause","pip 安装 reportlab","约 8MB",
    "中文字体需另行配置","pdf报表 生成报告 图表",
    ["表格/图表排版生成"],["PDF 报告"],["中文字体嵌入","分页检查"],
    pip=["reportlab==4.2.5"],import_name="reportlab"),
 # 采购
 _p("procurement-compare","采购比价与供应商评估包","procurement","knowledge","询价单、三家比价表、TCO 总成本、供应商评分方法",
    ["研究","审查","总控"],"https://github.com/Dolibarr/dolibarr","方法内置（clean-room）","内置即用","—",
    "价格须以正式报价单为准","采购 比价 询价 供应商 报价 选型",
    ["统一规格询价口径","比价含税/运费/账期/质保"],["比价表","采购建议"],["规格一致性","报价有效期","付款条件"]),
 _p("erpnext","ERPNext 企业资源计划","procurement","heavy","采购/库存/销售/财务一体化 ERP",
    ["总控","制作"],"https://github.com/frappe/erpnext","GPL-3.0","官方 Docker/服务器部署引导","服务器级",
    "部署运维重，GPL 分发注意","erp 进销存 库存 采购系统",
    ["采购订单与库存联动"],["ERP 系统"],["备份策略","权限分级"],command="bench"),
 _p("dolibarr","Dolibarr ERP/CRM","procurement","heavy","轻量采购、订单、发票管理",
    ["总控","制作"],"https://github.com/Dolibarr/dolibarr","GPL-3.0","官方安装包下载引导","约 100MB+PHP环境",
    "需 PHP/MySQL 环境","erp crm 订单 发票 采购管理",
    ["供应商与采购订单管理"],["业务系统"],["数据备份"],command="dolibarr"),
 # 电气图纸
 _p("schemdraw","电气原理图绘制（Schemdraw）","electrical","tool","代码生成电气/电子原理图，符号规范",
    ["制作"],"https://github.com/cdelker/schemdraw","MIT","pip 安装 schemdraw","约 3MB",
    "复杂工程图仍需 CAD 复核","电气图纸 原理图 电路图 符号 接线图",
    ["元件符号代码化绘制","标注参数与位号"],["原理图 SVG/PNG"],["位号唯一","参数标注完整"],
    pip=["schemdraw==0.19.1"],import_name="schemdraw"),
 _p("ezdxf","DXF 图纸读写（ezdxf）","electrical","tool","生成/修改 DXF 二维图纸，图层标注规范",
    ["制作"],"https://github.com/mozman/ezdxf","MIT","pip 安装 ezdxf","约 10MB",
    "DWG 需转换","dxf cad 二维图纸 电气图 机械图",
    ["图层/线型/标注程序化"],["DXF 图纸"],["比例与单位","图框标题栏"],
    pip=["ezdxf==1.3.5"],import_name="ezdxf"),
 _p("qelectrotech","QElectroTech 电气 CAD","electrical","heavy","专业电气原理图与柜体接线图，元件库丰富",
    ["制作"],"https://qelectrotech.org/","GPL-2.0","官网下载安装引导","约 300MB",
    "学习曲线陡","电气cad 配电柜 接线图 原理图软件",
    ["元件库拖拽绘图","端子排生成"],["电气图纸"],["标准符号库","线号规则"],command="qelectrotech"),
 _p("electrical-standards","电气设计规范包","electrical","knowledge","GB/IEC 电气符号、线缆选型、配电计算检查方法",
    ["审查","制作"],"https://github.com/cdelker/schemdraw","方法内置（clean-room）","内置即用","—",
    "规范以现行国标原文为准","电气 规范 选型 配电 线缆 计算",
    ["负荷计算与线缆截面校验"],["计算书"],["载流量","短路校验","接地方式"]),
 # 机械
 _p("build123d","参数化 3D 建模（build123d）","mechanical","tool","代码参数化建模，导出 STEP/STL，适合零件族",
    ["制作"],"https://github.com/gumyr/build123d","Apache-2.0","pip 安装 build123d","约 200MB（含OCCT）",
    "体积大，首次安装慢","3d建模 零件 参数化 step 机械设计",
    ["参数驱动建模","导出 STEP/STL"],["3D 模型","工程图数据"],["尺寸链","公差标注"],
    pip=["build123d==0.9.1"],import_name="build123d"),
 _p("cadquery","CadQuery 参数化建模","mechanical","tool","Python 参数化 CAD，装配与导出",
    ["制作"],"https://github.com/CadQuery/cadquery","Apache-2.0","pip 安装 cadquery","约 300MB",
    "依赖重","cadquery 参数化 cad 装配",
    ["链式建模 API"],["STEP/STL 模型"],["干涉检查"],
    pip=["cadquery==2.4.0"],import_name="cadquery"),
 _p("freecad","FreeCAD 三维 CAD","mechanical","heavy","完整机械设计、装配、工程图、有限元",
    ["制作"],"https://github.com/FreeCAD/FreeCAD","LGPL-2.1","官网下载安装引导","约 1GB",
    "大软件，脚本 API 可自动化","freecad 机械设计 三维 装配 工程图",
    ["PartDesign 建模","TechDraw 工程图"],["机械图纸","3D 模型"],["公差配合","材料表"],command="FreeCAD"),
 _p("librecad","LibreCAD 二维 CAD","mechanical","heavy","轻量二维机械制图 DXF",
    ["制作"],"https://github.com/LibreCAD/LibreCAD","GPL-2.0","官网下载安装引导","约 100MB",
    "功能弱于商业 CAD","二维cad 机械制图 dxf",
    ["二维绘图与标注"],["DXF 图纸"],["尺寸标注完整"],command="librecad"),
 # 电子 PCB
 _p("kicad","KiCad PCB 设计","electronics","heavy","原理图、PCB 布局布线、Gerber 输出全流程",
    ["制作"],"https://www.kicad.org/","GPL-3.0","官网下载安装引导","约 1.5GB",
    "大软件；高速板需经验复核","pcb 电路板 kicad 原理图 布线 gerber",
    ["原理图→PCB→Gerber","DRC 检查"],["PCB 文件","Gerber","BOM"],["DRC 无错误","封装核对"],command="kicad"),
 _p("skidl","SKiDL 电路代码化","electronics","tool","代码描述电路连接，生成网表对接 KiCad",
    ["制作"],"https://github.com/devbisme/skidl","MIT","pip 安装 skidl","约 5MB",
    "需配合 KiCad 库","电路 网表 skidl 电子设计",
    ["代码化连接与 ERC"],["网表"],["ERC 检查"],
    pip=["skidl==1.2.3"],import_name="skidl"),
 _p("ngspice","ngspice 电路仿真","electronics","heavy","模拟电路 SPICE 仿真验证",
    ["审查","制作"],"https://ngspice.sourceforge.io/","BSD 类","官网下载引导","约 50MB",
    "模型库需自备","仿真 spice 模拟电路 验证",
    ["瞬态/交流分析"],["仿真报告"],["器件模型来源"],command="ngspice"),
 # 单片机
 _p("platformio","PlatformIO 嵌入式开发","mcu","tool","多芯片固件工程、库管理、烧录调试",
    ["制作"],"https://github.com/platformio/platformio-core","Apache-2.0","pip 安装 platformio","约 50MB+工具链",
    "首次下载工具链大","单片机 固件 stm32 esp32 嵌入式 烧录",
    ["工程配置与编译烧录"],["固件"],["串口日志验证","看门狗"],
    pip=["platformio==6.1.16"],import_name="platformio",command="pio"),
 _p("esp-idf","ESP-IDF（乐鑫）","mcu","heavy","ESP32 系列官方开发框架",
    ["制作"],"https://github.com/espressif/esp-idf","Apache-2.0","官方安装器引导","数 GB",
    "体积大","esp32 esp-idf 物联网 固件",
    ["FreeRTOS 任务与外设驱动"],["固件"],["分区表","OTA 策略"],command="idf.py"),
 _p("arduino-cli","Arduino CLI","mcu","heavy","Arduino 生态命令行编译烧录",
    ["制作"],"https://github.com/arduino/arduino-cli","GPL-3.0","官方下载引导","约 50MB",
    "库质量参差","arduino 单片机 原型",
    ["板卡与库管理"],["固件"],["引脚冲突检查"],command="arduino-cli"),
 _p("mcu-hardware","单片机硬件设计包","mcu","knowledge","电源/复位/时钟/接口电路与 EMC 检查方法",
    ["审查","制作"],"https://github.com/devbisme/skidl","方法内置（clean-room）","内置即用","—",
    "量产前须实测","单片机硬件 电源 emc 接口电路",
    ["最小系统检查清单"],["硬件方案"],["电源裕量","ESD 防护"]),
 # PLC
 _p("iec61131","IEC 61131-3 编程规范包","plc","knowledge","ST/LD/FBD 编程规范、状态机与联锁设计方法（适用 CODESYS/各品牌 PLC）",
    ["制作","审查"],"https://github.com/beremiz/beremiz","方法内置（clean-room）","内置即用","—",
    "CODESYS 本体为商业软件，本包只含方法","plc codesys 结构化文本 st 梯形图 联锁",
    ["状态机建模","联锁与急停逻辑"],["PLC 程序","IO 表"],["急停硬接线","断电恢复"]),
 _p("beremiz","Beremiz 开源 PLC IDE","plc","heavy","IEC 61131-3 编程与运行时",
    ["制作"],"https://github.com/beremiz/beremiz","GPL-3.0","官方下载/源码引导","约 200MB",
    "生态小于商业 PLC","beremiz plc ide 开源plc",
    ["ST/LD 编程编译"],["PLC 程序"],["目标机兼容"],command="beremiz"),
 _p("openplc","OpenPLC 开源运行时","plc","heavy","树莓派/工控机软 PLC 运行时",
    ["制作"],"https://github.com/thiagoralves/OpenPLC_v3","GPL-3.0","官方安装引导","约 100MB",
    "实时性有限，关键联锁慎用","openplc 软plc 运行时",
    ["Modbus 从站配置"],["PLC 运行时"],["扫描周期实测"],command="openplc"),
 # 协议
 _p("pymodbus","Modbus 协议（pymodbus）","protocols","tool","Modbus RTU/TCP 主从站通讯与调试",
    ["制作"],"https://github.com/pymodbus-dev/pymodbus","BSD-3-Clause","pip 安装 pymodbus","约 5MB",
    "寄存器表须以设备手册为准","modbus rtu tcp 485 通讯 寄存器",
    ["主站轮询与异常处理"],["通讯程序","点表"],["字节序","超时重试"],
    pip=["pymodbus==3.6.9"],import_name="pymodbus"),
 _p("opcua","OPC UA（asyncua）","protocols","tool","OPC UA 客户端/服务器，工业互联",
    ["制作"],"https://github.com/FreeOpcUa/opcua-asyncio","LGPL-3.0","pip 安装 asyncua","约 10MB",
    "证书安全配置需规划","opcua opc ua 工业互联",
    ["节点浏览订阅"],["通讯程序"],["证书与权限"],
    pip=["asyncua==1.1.5"],import_name="asyncua"),
 _p("mqtt","MQTT（paho-mqtt）","protocols","tool","MQTT 发布订阅，物联网消息",
    ["制作"],"https://github.com/eclipse-paho/paho.mqtt.python","EPL-2.0/EDL-1.0","pip 安装 paho-mqtt","约 2MB",
    "Broker 需自备/云服务","mqtt 物联网 消息 发布订阅",
    ["主题规划与 QoS"],["通讯程序"],["遗嘱消息","断线重连"],
    pip=["paho-mqtt==2.1.0"],import_name="paho"),
 _p("python-can","CAN 总线（python-can）","protocols","tool","CAN/CANopen 报文收发与离线分析",
    ["制作","研究"],"https://github.com/hardbyte/python-can","LGPL-3.0","pip 安装 python-can","约 5MB",
    "需 CAN 硬件适配器","can总线 canopen 报文 汽车 工业",
    ["报文解析与日志回放"],["分析报告"],["波特率","终端电阻"],
    pip=["python-can==4.5.0"],import_name="can"),
 _p("industrial-protocols","工业协议选型包","protocols","knowledge","Profinet/EtherCAT/S7/BACnet/DNP3/IEC104 选型与点表方法",
    ["研究","审查"],"https://github.com/FreeOpcUa/opcua-asyncio","方法内置（clean-room）","内置即用","—",
    "专有协议栈多为商业授权","profinet ethercat s7 bacnet 协议选型 工业通讯",
    ["协议对比与网关方案"],["选型报告","点表"],["实时性要求","授权费用"]),
 # 软件
 _p("tauri","Tauri 桌面应用","software","heavy","Rust+Web 前端做小体积桌面软件",
    ["制作"],"https://github.com/tauri-apps/tauri","MIT/Apache-2.0","官方脚手架引导（需 Rust/Node）","工具链数 GB",
    "需 Rust 环境","桌面软件 电脑端 tauri 客户端",
    ["前端+系统 API"],["桌面应用"],["自动更新","签名"],command="cargo"),
 _p("flutter","Flutter 跨平台","software","heavy","一套代码做手机/桌面应用",
    ["制作"],"https://github.com/flutter/flutter","BSD-3-Clause","官网 SDK 下载引导","数 GB",
    "包体积较大","手机app 跨平台 flutter 移动端",
    ["Widget 界面与状态管理"],["手机应用"],["真机测试","应用商店规范"],command="flutter"),
 _p("electron","Electron 桌面应用","software","tool","Web 技术做桌面软件（体积大但生态全）",
    ["制作"],"https://github.com/electron/electron","MIT","npm 安装 electron","约 150MB/应用",
    "体积与内存占用大","electron 桌面应用 电脑软件",
    ["主/渲染进程架构"],["桌面应用"],["自动更新","代码签名"],command="electron"),
 _p("capacitor","Capacitor 移动应用","software","tool","Web 应用打包 iOS/Android",
    ["制作"],"https://github.com/ionic-team/capacitor","MIT","npm 安装 @capacitor/core","约 50MB",
    "上架需开发者账号","手机app capacitor 移动应用 打包",
    ["原生插件桥接"],["手机应用"],["权限声明","隐私政策"],command="npx"),
 _p("software-delivery","软件交付规范包","software","knowledge","需求拆解、版本管理、测试与发布检查方法",
    ["总控","审查"],"https://github.com/tauri-apps/tauri","方法内置（clean-room）","内置即用","—",
    "—","软件开发 需求 测试 发布 版本",
    ["里程碑与验收用例"],["软件产品"],["回归测试","备份回滚"]),
# 视频制作（v1.2.1 新增，2026-12-29 核实官方仓库/许可证）
 _p("ffmpeg-edit","视频剪辑合成（FFmpeg）","video","tool","裁剪拼接、转码、字幕烧录、抽帧、音画合成一条命令完成",
    ["制作"],"https://ffmpeg.org/","LGPL-2.1+（含 GPL 组件的构建为 GPL，分发须核对构建选项）",
    "pip 安装 imageio-ffmpeg（内置静态 ffmpeg）或官网下载","约 30MB",
    "编码参数不当会糊/体积暴涨；素材版权须自查","视频 剪辑 合成 转码 裁剪 拼接 短视频 成片",
    ["-ss/-t 精确裁剪与 concat 拼接","字幕烧录与响度归一化 loudnorm","抽帧做封面候选"],
    ["成片 MP4","剪辑工程记录（命令清单）"],["分辨率/帧率符合平台","音画同步","首尾无黑帧"],
    pip=["imageio-ffmpeg==0.5.1"],import_name="imageio_ffmpeg",command="ffmpeg",
    knowledge=["容器/编码/码率三概念分清：MP4 是容器，H.264/H.265 是编码",
               "竖屏 1080x1920、横屏 1920x1080，帧率与素材一致防抖动"],
    pitfalls=["直接用侵权音乐/素材发布","码率过低画质糊还以为是平台压缩",
              "字幕烧录后没抽查错别字"]),
 _p("faster-whisper","语音识别字幕（faster-whisper）","video","tool","本地语音转文字生成带时间轴字幕，不上传音频",
    ["制作","研究"],"https://github.com/SYSTRAN/faster-whisper","MIT（模型权重同为 MIT 口径）",
    "pip 安装 faster-whisper，首次运行下载模型","约 100MB+模型(75MB-3GB)",
    "专有名词识别易错，须人工校对","字幕 语音识别 转文字 口播 配音稿 whisper",
    ["VAD 切分后逐段识别","导出 SRT 并校对专有名词"],["SRT 字幕","逐字稿"],["时间轴与口播对齐","专有名词校对"],
    pip=["faster-whisper==1.1.0"],import_name="faster_whisper",
    knowledge=["模型越大越准越慢：small 平衡，large-v3 最准",
               "字幕每行≤16字、停留≥1秒才可读"],
    pitfalls=["识别结果不校对直接烧录","模型下载中断误判装好"]),
 _p("edge-tts","配音合成（edge-tts）","video","tool","中文神经语音配音，带词级时间戳可同步字幕",
    ["制作"],"https://github.com/rany2/edge-tts","LGPL-3.0（调用微软在线服务，须遵守其服务条款）",
    "pip 安装 edge-tts","约 5MB（在线服务）",
    "文本会发送到微软服务器，敏感文案勿用；服务可能限流/变更","配音 tts 语音合成 旁白 朗读",
    ["选中文音色生成 MP3+SRT","语速/音调微调贴合画面"],["配音 MP3","同步字幕"],["试听无吞字","音量与背景音乐平衡"],
    pip=["edge-tts==7.0.2"],import_name="edge_tts",
    knowledge=["断句与停顿靠标点控制，数字读法要写全称",
               "配音先行再剪画面，节奏更稳"],
    pitfalls=["敏感文案发到在线服务","整段一口气合成导致语调平"]),
 _p("piper-tts","本地配音（Piper TTS）","video","tool","离线神经语音合成，文案不出本机",
    ["制作"],"https://github.com/OHF-Voice/piper1-gpl","GPL-3.0（引擎）；每个音色模型另有数据集许可证须逐个核对",
    "pip 安装 piper-tts 并下载音色模型","约 50MB+音色模型",
    "GPL 传染性与音色许可证双重核对；中文音色选择有限","本地配音 离线tts piper 语音合成",
    ["下载音色模型后本地合成","与字幕时间轴对齐"],["配音 WAV"],["音色许可证核对","试听自然度"],
    pip=["piper-tts==1.3.0"],import_name="piper",
    knowledge=["离线优先保隐私，在线优先保音质，按敏感度选",
               "采样率与成片一致防变调"],
    pitfalls=["只看引擎许可证漏看音色许可证","旧 rhasspy/piper 已归档别装错源"]),
 _p("pillow-cover","封面生成（Pillow）","video","tool","程序化生成视频封面/海报：大字标题、描边、批量套版",
    ["制作"],"https://github.com/python-pillow/Pillow","HPND（类 MIT）",
    "pip 安装 Pillow","约 10MB","字体版权须自查，商用选开源字体","封面 海报 缩略图 大字标题 图片生成",
    ["模板套版批量出图","标题描边与安全区留白"],["封面图 PNG/JPG"],["手机小图可读","文字不贴边"],
    pip=["Pillow==11.1.0"],import_name="PIL",
    knowledge=["封面三秒原则：一眼看懂主题+一个大字钩子",
               "竖屏封面比例 3:4 与 9:16 各备一版"],
    pitfalls=["用未授权字体/图片商用","字太小手机上看不清"]),
 _p("remotion-motion","动效模板（Remotion 类）","video","heavy","用 React 代码做参数化动效视频：片头、数据动画、批量模板渲染",
    ["制作"],"https://github.com/remotion-dev/remotion","源码可见专有许可：个人/≤3人团队/非营利免费商用，更大组织需 Company License（非开源）",
    "npm 脚手架引导（需 Node）","工具链约 500MB",
    "许可证不是开源，团队超 3 人须购授权；渲染吃 CPU","动效 片头 动画模板 remotion 数据视频",
    ["组件化场景与参数化文案","批量渲染多版本"],["动效成片","模板工程"],["授权资格核对","渲染帧率一致"],
    command="npx",
    knowledge=["动效服务于信息：入场/强调/转场三类够用，别堆特效",
               "缓动曲线决定高级感，参数见 ui_motion_design 技能"],
    pitfalls=["误以为开源免费商用无限制","模板里写死文案无法批量复用"]),
 _p("short-video-pipeline","批量短视频流水线包","video","knowledge","选题→脚本→配音→剪辑→字幕→封面→发布清单的批量生产方法",
    ["总控","制作","审查"],"https://ffmpeg.org/","方法内置（clean-room）","内置即用","—",
    "平台规则与版权逐条核对，发布走审批","短视频 批量 视频流水线 抖音 快手 小红书视频",
    ["模板化脚本结构（钩子-干货-结尾）","批量任务单与素材命名规范","发布前检查清单"],
    ["成片包（视频+字幕+封面+文案）"],["钩子前3秒","字幕校对","封面可读","发布走审批"],
    knowledge=["一条视频一个观点，完播率靠结构不靠堆料",
               "素材库先行：空镜/音乐/字体全部授权可查"],
    pitfalls=["批量产出同质化被限流","没走审批直接发布","音乐侵权"]),
 _p("mobile-compress","手机压缩版导出包","video","knowledge","成片另导出手机友好版：720p/H.264/码率与体积控制参数",
    ["制作"],"https://ffmpeg.org/","方法内置（clean-room）","内置即用","—",
    "压缩过度画质损失不可逆，保留原片","手机压缩 导出 720p 体积 压缩视频",
    ["CRF 23-28 + 720p 缩放","faststart 让手机边下边播"],["手机压缩版 MP4"],["体积≤原片1/3","手机实测可播"],
    knowledge=["CRF 每+6 码率约减半，23 为常用平衡点",
               "moov 原子前置（faststart）决定打开速度"],
    pitfalls=["只交大文件手机打不开","覆盖原片无法返工"]),
]

# 扩充目录：42 个核实过的优秀开源能力包，见 catalog_extra.py
from .catalog_extra import EXTRA_PACKS as _EXTRA_PACKS
for _row in _EXTRA_PACKS:
    CATALOG.append(_p(*_row[:15], pip=_row[15], import_name=_row[16],
                      command=_row[17]))
del _row, _EXTRA_PACKS

# 公司职能部门（会计/采购扩充/行政/人事/工程/法律/销售）：见 catalog_functions.py
from .catalog_functions import FUNCTION_PACKS as _FUNCTION_PACKS
for _row in _FUNCTION_PACKS:
    CATALOG.append(_p(*_row[:-1], **_row[-1]))
del _row, _FUNCTION_PACKS

# 产出质量门禁（抗刷分版）：按类别给每个能力包的五部分
# （专业知识/工具技能/交付模板/质量清单/防坑）统一追加本体验证口径。
# 回执时规则评分真实产物本体：注释藏词不计数、重复/占位封顶、类型
# 由任务 deliverable 锁定、审查复评核对产物哈希，未达档位不能通过。
_DRAWING_GUIDANCE = {
    "professional_knowledge": [
        "图纸本体验证：SVG 数图元、DXF 数实体，标题栏/比例/单位须在"
        "图面可见文字中，注释里写的不计数；二进制 CAD（DWG/STEP/STL）"
        "验魔数与实体/三角面，标题栏靠伴随说明补齐"],
    "tool_skills": [
        "导出后自检图元/实体计数与图层分组，空图、只有标题栏文字的图"
        "不得提交回执"],
    "deliverable_template": [
        "图纸本体 + 标题栏（图名/图号/设计/审核/日期）+ 比例 + 单位 + "
        "图层；二进制 CAD 另附标题栏说明或预览图并登记进回执"],
    "quality_checklist": [
        "质量门禁：图元/实体计数达标、标题栏/比例/单位/图层齐全，"
        "规则评分达本线档位阈值"],
    "pitfalls": [
        "把标题栏关键词藏进 SVG 注释刷分（评分前剥离注释）",
        "改扩展名冒充图纸（魔数核对封顶）"],
}
_SOFTWARE_GUIDANCE = {
    "professional_knowledge": [
        "密钥扫描无同行豁免：真实密钥旁注释写 example 仍判硬编码，"
        "占位值用 your_api_key 形式、真值走环境变量；测试证据须结构化"
        "（用例+断言+带数量的运行结果）"],
    "tool_skills": [
        "提交前跑完整测试并登记结果数量（如 Ran 12 tests OK / "
        "12 passed），只写「测试通过」不算证据"],
    "deliverable_template": [
        "源码 + README（安装/运行/配置）+ 测试文件 + 带数量的测试结果记录"],
    "quality_checklist": [
        "质量门禁：README + 结构化测试证据 + 错误处理齐全，无硬编码"
        "密钥/危险函数，规则评分达本线档位阈值"],
    "pitfalls": [
        "密钥加 # example 注释试图豁免扫描",
        "空测试文件加一句「全部通过」冒充测试证据",
        "复制同一函数凑代码量（完整度按去重行计）"],
}
_QUALITY_GUIDANCE_BY_CATEGORY = {
    "docs": {
        "professional_knowledge": [
            "AI 味规则检测口径：套话词表密度、段落/句式重复率、具体性"
            "（数字/日期/专名/来源唯一值密度）；篇幅按去重段落计，"
            "HTML 注释/style/script 在评分前剥离"],
        "tool_skills": [
            "用内置五类模板（方案/招投标/报告/报价/合同）生成后逐项"
            "填实：响应矩阵逐条对应、报价明细勾稽出大小写、合同条款"
            "编号与签章齐全，表格按章节归位"],
        "deliverable_template": [
            "封面+目录+页眉页脚页码+真实数据表+数值有变化的图表；"
            "纪要/通知等短交付物按要素齐全交付，不灌水凑篇幅"],
        "quality_checklist": [
            "质量门禁：标题层级/目录/真实数据表/页眉页脚页码/图表齐全，"
            "占位套话清零，AI 味三指标达标，规则评分达本线档位阈值",
            "高级排版优先用内置文档模板，不交粗糙纯文本、不交空模板"],
        "pitfalls": [
            "套话段落重复复制凑篇幅（重复占比封顶）",
            "关键词藏进 HTML 注释/style 刷分（评分前剥离）",
            "空模板套话填充冒充成稿（占位检测拦截）",
            "表格只有表头/数值全等冒充数据表"],
    },
    "procurement": {
        "professional_knowledge": [
            "数据本体验证：重复行去重计、空值率、合计与明细和勾稽；"
            "报价金额大小写一致且与明细合计一致"],
        "tool_skills": [
            "比价表逐行核对规格口径，合计行用公式或复算校验，异常行"
            "单独列清单并注明来源"],
        "deliverable_template": [
            "比价/台账表（表头+去重数据行+合计勾稽）+ 报价大小写 + "
            "异常清单"],
        "quality_checklist": [
            "质量门禁：数据行去重后完整、空值率达标、合计勾稽通过，"
            "规则评分达本线档位阈值"],
        "pitfalls": [
            "复制同一行凑数据量（重复行封顶）",
            "合计手填与明细和不一致"],
    },
    "electrical": _DRAWING_GUIDANCE,
    "mechanical": _DRAWING_GUIDANCE,
    "electronics": _DRAWING_GUIDANCE,
    "mcu": _SOFTWARE_GUIDANCE,
    "plc": _SOFTWARE_GUIDANCE,
    "protocols": _SOFTWARE_GUIDANCE,
    "software": _SOFTWARE_GUIDANCE,
    "video": {
        "professional_knowledge": [
            "视频本体验证：MP4 box 解析时长/音轨/分辨率/mdat，零填充"
            "假视频与改名文件封顶；字幕按 cue 数与覆盖时长评，封面按"
            "图头解析的真实尺寸评，文件名标注不计数"],
        "tool_skills": [
            "导出后核对时长、音轨、分辨率与码率，字幕逐句校对时间轴，"
            "成片+字幕+封面全部登记进回执产物（未登记伴随文件不计数）"],
        "deliverable_template": [
            "成片 MP4（横屏 1920x1080/竖屏 1080x1920）+ SRT 字幕"
            "（cue 数与时长匹配）+ 封面图（至少 720x720）+ 手机压缩版"],
        "quality_checklist": [
            "质量门禁：容器/时长/音轨解析通过、字幕 cue 与封面尺寸"
            "达标、码率合理，规则评分达本线档位阈值"],
        "pitfalls": [
            "零填充或改名文件冒充成片（box 解析+魔数核对）",
            "只有 1 条字幕 cue 冒充字幕齐全",
            "封面是假图/小图（图头尺寸解析）"],
    },
}
# 兼容旧引用名
_QUALITY_GUIDANCE_BY_CATEGORY["office"] = _QUALITY_GUIDANCE_BY_CATEGORY["docs"]
_QUALITY_GUIDANCE_BY_CATEGORY["sales"] = _QUALITY_GUIDANCE_BY_CATEGORY["procurement"]
_QUALITY_CHECKLIST_BY_CATEGORY = {
    cat: guidance["quality_checklist"]
    for cat, guidance in _QUALITY_GUIDANCE_BY_CATEGORY.items()}


def _apply_quality_guidance(pack):
    """把抗刷分质量口径注入能力包五部分与 checklist（去重）。"""
    guidance = _QUALITY_GUIDANCE_BY_CATEGORY.get(pack.get("category"), {})
    five = pack.setdefault("skill_five", {})
    for key, items in guidance.items():
        bucket = five.setdefault(key, [])
        for item in items:
            if item not in bucket:
                bucket.append(item)
    for item in guidance.get("quality_checklist", []):
        if item not in pack["checklist"]:
            pack["checklist"].append(item)
    return pack


for _pack in CATALOG:
    _apply_quality_guidance(_pack)
del _pack

def _state_path(root): return Path(root) / "capabilities.json"

def _load(root):
    # 损坏 JSON 隔离备份（.corrupt-*）后按空状态处理，不覆盖原文件
    d = security_mod.load_json_file(_state_path(root), None)
    if isinstance(d, dict):
        d.setdefault("custom", []); d.setdefault("assignments", {})
        d.setdefault("installed", {})
        if not isinstance(d["custom"], list):
            d["custom"] = []
        return d
    return {"custom": [], "assignments": {}, "installed": {}}

def _save(root, state):
    security_mod.atomic_write_json(_state_path(root), state)

def all_packs(root):
    return CATALOG + _load(root)["custom"]

def get_pack(root, pack_id):
    for p in all_packs(root):
        if p["id"] == pack_id: return p
    raise ValidationError(f"能力包不存在：{pack_id}")

def install_status(root, pack):
    state = _load(root)
    if pack["tier"] == "knowledge":
        return {"status": "ready", "label": "内置即用"}
    rec = state["installed"].get(pack["id"])
    if pack.get("import_name"):
        env = Path(root) / "capability_env" / pack["id"]
        found = importlib.util.find_spec(pack["import_name"]) is not None \
            or any(env.glob(f"**/{pack['import_name']}*")) if env.exists() \
            else importlib.util.find_spec(pack["import_name"]) is not None
        if found:
            return {"status": "installed", "label": "已安装",
                    "detail": (rec or {}).get("sample", "")}
    if pack.get("command") and shutil.which(pack["command"]):
        return {"status": "installed", "label": "已检测到",
                "detail": shutil.which(pack["command"])}
    if pack["tier"] == "heavy":
        return {"status": "guide", "label": "需官方下载安装"}
    return {"status": "not_installed", "label": "未安装"}

def catalog_view(root, query="", category=""):
    state = _load(root)
    out = []
    for p in all_packs(root):
        if category and p["category"] != category: continue
        if query and query.lower() not in (
                p["name"] + p["solves"] + p["keywords"]).lower(): continue
        item = {k: p[k] for k in ("id","name","category","tier","solves",
                "roles","source_url","license","install","size","risk",
                "usage","deliverables","checklist","verified_at","skill_five")}
        item["builtin"] = p.get("builtin", False)
        item["has_skill_body"] = bool(p.get("skill_body"))
        item["install_status"] = install_status(root, p)
        item["assigned"] = [
            {"line_id": lid, "role": a["role"]}
            for lid, lst in state["assignments"].items()
            for a in lst if a["pack_id"] == p["id"]]
        out.append(item)
    return {"categories": [{"id": c, "name": n} for c, n in CATEGORIES],
            "packs": out, "total": len(out)}

def recommend(root, text, roles=None):
    """白话描述→推荐能力包+岗位分配（关键词规则，标注理由）。"""
    text = (text or "").lower()
    role_names = [r.get("name", "") for r in (roles or []) if isinstance(r, dict)]
    scored = []
    for p in all_packs(root):
        hits = [k for k in p["keywords"].split() if k.lower() in text]
        if not hits: continue
        role = next((r for r in role_names
                     if any(h in r for h in p["roles"])), None) \
            or (p["roles"][0] if p["roles"] else "制作")
        scored.append({"pack_id": p["id"], "name": p["name"],
                       "category": p["category"], "tier": p["tier"],
                       "license": p["license"], "size": p["size"],
                       "install": p["install"], "risk": p["risk"],
                       "role": role, "score": len(hits),
                       "reason": "描述命中「" + "、".join(hits[:4]) + "」",
                       "install_status": install_status(root, p)})
    scored.sort(key=lambda x: -x["score"])
    return {"recommendations": scored[:12],
            "method_label": "关键词规则匹配（非 AI 判断），请勾选确认"}

def assign_packs(store, line_id, selections):
    """把能力包赋予岗位：合并进岗位 capability_pack 并落库。"""
    from . import tasks as tasks_mod
    if selections is not None and not isinstance(selections, list):
        raise ValidationError("selections 必须是列表")
    roles = tasks_mod.list_roles(store, line_id)
    # 先全量校验（包存在+指定岗位存在），任一坏整体拒绝不半赋予
    plan = []
    for sel in selections or []:
        if not isinstance(sel, dict):
            raise ValidationError("能力包选择每项必须是对象")
        pack = get_pack(store.root, sel.get("pack_id", ""))
        role_name = sel.get("role") or ""
        if role_name:
            target = tasks_mod.find_role(store, line_id, role_name)
            if target is None:
                names = "、".join(r["name"] for r in roles)
                raise ValidationError(
                    f"本线没有岗位「{role_name}」，能力包「{pack['name']}」"
                    f"赋予已拒绝；现有岗位：{names or '（无）'}")
        else:
            target = next((r for r in roles if any(
                h in r["name"] or h == r.get("role")
                for h in pack["roles"])), None) or (roles[0] if roles else None)
            if target is None:
                raise ValidationError(
                    f"本线还没有岗位，能力包「{pack['name']}」无处赋予")
        # target 必须是 roles 列表里的同一对象，save_roles 才落库
        target = next(r for r in roles if r["id"] == target["id"])
        plan.append((pack, target))
    state = _load(store.root)
    records = []
    for pack, target in plan:
        cp = target.get("capability_pack") or {}
        packs = cp.setdefault("open_source_packs", [])
        if not any(x.get("id") == pack["id"] for x in packs):
            packs.append({"id": pack["id"], "name": pack["name"],
                          "source_url": pack["source_url"],
                          "license": pack["license"],
                          "usage": pack["usage"],
                          "deliverables": pack["deliverables"],
                          "checklist": pack["checklist"],
                          "skill_five": pack.get("skill_five", {}),
                          "skill_five": pack.get("skill_five", {}),
                          "skill_body": (pack.get("skill_body") or "")[:8000],
                          "install_status": install_status(
                              store.root, pack)["label"]})
        tools = cp.setdefault("tools", [])
        if pack["name"] not in tools: tools.append(pack["name"])
        five = pack.get("skill_five") or {}
        bs = cp.setdefault("builtin_skills", {})
        names = bs.setdefault("capability_packs", [])
        if pack["name"] not in names: names.append(pack["name"])
        for key in ("professional_knowledge", "tool_skills",
                    "deliverable_template", "quality_checklist",
                    "pitfalls"):
            merged = bs.setdefault(key, [])
            for item in five.get(key, []):
                if item not in merged: merged.append(item)
        five = pack.get("skill_five") or {}
        bs = cp.setdefault("builtin_skills", {})
        names = bs.setdefault("capability_packs", [])
        if pack["name"] not in names: names.append(pack["name"])
        for key in ("professional_knowledge", "tool_skills",
                    "deliverable_template", "quality_checklist",
                    "pitfalls"):
            merged = bs.setdefault(key, [])
            for item in five.get(key, []):
                if item not in merged: merged.append(item)
        target["capability_pack"] = cp
        records.append({"pack_id": pack["id"], "role": target["name"]})
    if records:
        tasks_mod.save_roles(store, line_id, roles)
        cur = state["assignments"].setdefault(line_id, [])
        for r in records:
            if r not in cur: cur.append(r)
        _save(store.root, state)
    return {"assigned": records}

def line_assignments(root, line_id):
    state = _load(root)
    out = []
    for a in state["assignments"].get(line_id, []):
        try: p = get_pack(root, a["pack_id"])
        except ValidationError: continue
        out.append({**a, "name": p["name"], "tier": p["tier"],
                    "install_status": install_status(root, p)})
    return {"assignments": out}

def unassign_pack(store, line_id, pack_id, role):
    from . import tasks as tasks_mod
    get_pack(store.root, pack_id)  # 包不存在直接报错
    roles_now = tasks_mod.list_roles(store, line_id)
    if role and tasks_mod.find_role(store, line_id, role) is None:
        raise ValidationError(f"本线没有岗位「{role}」，取消赋予已拒绝")
    state = _load(store.root)
    lst = state["assignments"].get(line_id, [])
    state["assignments"][line_id] = [
        a for a in lst if not (a["pack_id"] == pack_id and a["role"] == role)]
    _save(store.root, state)
    roles = tasks_mod.list_roles(store, line_id)
    for r in roles:
        if r["name"] == role:
            cp = r.get("capability_pack") or {}
            cp["open_source_packs"] = [
                x for x in cp.get("open_source_packs", [])
                if x.get("id") != pack_id]
            r["capability_pack"] = cp
    tasks_mod.save_roles(store, line_id, roles)
    return line_assignments(store.root, line_id)

def install_pack(root, pack_id, confirm=False):
    pack = get_pack(root, pack_id)
    if pack["tier"] == "knowledge":
        return {"ok": True, "status": "ready", "message": "知识型能力包内置即用"}
    if pack["tier"] == "heavy":
        return {"ok": False, "status": "guide",
                "message": f"重型软件请到官方下载：{pack['source_url']}（{pack['install']}，{pack['size']}，许可证 {pack['license']}）",
                "install_status": install_status(root, pack)}
    if confirm is not True:
        return {"ok": False, "status": "needs_confirm",
                "message": (f"将从 PyPI 安装 {', '.join(pack['pip'] or [])}"
                            f"（{pack['size']}，许可证 {pack['license']}，"
                            f"来源 {pack['source_url']}）到隔离目录，确认后安装")}
    specs = pack["pip"] or []
    if not specs or not all("==" in spec for spec in specs):
        return {"ok": False, "status": "failed",
                "message": "目录未指定固定版本，已拒绝安装（防供应链漂移）"}
    if not security_mod.is_safe_path_segment(pack["id"]):
        raise ValidationError(f"能力包 id 不合法：{pack['id']}")
    target = Path(root) / "capability_env" / pack["id"]
    if target.is_symlink() or target.parent.is_symlink():
        raise ValidationError("能力包隔离目录含符号链接，已拒绝安装")
    target.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "install", "--target", str(target),
           "--disable-pip-version-check", "--no-input", *specs]
    try:
        r = security_mod.run_command(
            cmd, timeout=600,
            env=security_mod.minimal_env(
                {"PYTHONNOUSERSITE": "1",
                 "PIP_DISABLE_PIP_VERSION_CHECK": "1"}))
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "status": "failed",
                "message": f"安装失败：{e}。可手动执行 pip install {' '.join(specs)}"}
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-500:]
        return {"ok": False, "status": "failed",
                "message": f"安装失败（pip 退出码 {r.returncode}）：{tail}"}
    sample = "样品测试：安装目录已生成"
    if pack.get("import_name"):
        code = (f"import sys; sys.path.insert(0, {str(target)!r});"
                f"import {pack['import_name']}; print('import ok')")
        s = security_mod.run_command(
            [sys.executable, "-c", code], timeout=60,
            env=security_mod.minimal_env({"PYTHONNOUSERSITE": "1"}))
        if s.returncode != 0:
            # 装上了但 import 不了不算成功，不标记已安装
            return {"ok": False, "status": "failed",
                    "message": "安装后样品测试 import 失败，未标记"
                               f"已安装：{(s.stderr or '')[-300:]}"}
        sample = "样品测试 import 成功"
    state = _load(root)
    state["installed"][pack["id"]] = {"sample": sample}
    _save(root, state)
    return {"ok": True, "status": "installed", "message": sample,
            "install_status": install_status(root, pack)}

def add_custom_pack(root, url):
    m = re.match(r"https://github\.com/([\w.-]+)/([\w.-]+)/?$", (url or "").strip())
    if not m:
        raise ValidationError("请粘贴 GitHub 仓库链接，如 https://github.com/owner/repo")
    owner, repo = m.groups()
    if ".." in owner or ".." in repo or owner.startswith(".") \
            or repo.startswith("."):
        raise ValidationError("GitHub 仓库名不合法")
    api = f"https://api.github.com/repos/{owner}/{repo}"
    req = urllib.request.Request(api, headers={"User-Agent": "SmartOfficeAgent"})
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(req, timeout=15) as resp:
            d = json.loads(resp.read(1024 * 1024).decode("utf-8"))
    except Exception as e:
        raise ValidationError(f"抓取仓库信息失败：{e}")
    lic = (d.get("license") or {}).get("spdx_id") or "未声明（风险：默认保留所有权利，商用慎用）"
    risk = "许可证未声明，商用风险高" if "未声明" in lic else \
        ("GPL/AGPL 类：分发产品需评估传染性" if "GPL" in lic else "按许可证条款使用")
    pack = _p(f"custom-{owner}-{repo}".lower(), d.get("full_name", repo),
              "software", "knowledge",
              (d.get("description") or "用户新增开源项目")[:200],
              ["制作"], d.get("html_url", url), lic,
              "按仓库官方说明安装", "见仓库", risk,
              f"{repo} {d.get('description') or ''}",
              ["按官方文档使用，执行走审批与沙箱护栏"], ["按任务定义"],
              ["许可证核查", "来源可信度"])
    pack["builtin"] = False
    _apply_quality_guidance(pack)
    state = _load(root)
    if any(p["id"] == pack["id"] for p in all_packs(root)):
        raise ValidationError("该能力包已在库中")
    state["custom"].append(pack); _save(root, state)
    return {"pack": pack, "risk": risk}
