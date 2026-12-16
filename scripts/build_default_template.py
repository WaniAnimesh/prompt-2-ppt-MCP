"""Build the deterministic LectureForge default PowerPoint template (ENH-04 Stage 2).

Generates ``compiler/app/templates/default_template.pptx`` containing:
- Slide master with LectureForge WCAG-compliant theme color scheme (dk1/lt1/dk2/lt2/accent1-6)
- Theme font scheme (+mj-lt Aptos Display, +mn-lt Aptos)
- Six named layouts with real OOXML placeholders (Title idx=0, Body/Subtitle idx=1/2,
  Footer idx=10, Slide Number idx=11):
    0: Title Slide
    1: Title and Content
    2: Section Header
    3: Two Content
    4: Title Only
    5: Blank
"""
from __future__ import annotations

import zipfile
from pathlib import Path

ZIP_FIXED_TIMESTAMP: tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)

# 1 inch = 914400 EMU; 16:9 canvas = 13.333 x 7.5 in
SLIDE_W_EMU = 12191695
SLIDE_H_EMU = 6858000


def _emu(inches: float) -> int:
    return int(round(inches * 914400))


def _placeholder_sp(
    shape_id: int,
    name: str,
    ph_type: str,
    ph_idx: int,
    x_in: float,
    y_in: float,
    w_in: float,
    h_in: float,
) -> str:
    idx_attr = f' idx="{ph_idx}"' if ph_idx != 0 else ""
    type_attr = f' type="{ph_type}"' if ph_type else ""
    return (
        f"<p:sp>"
        f"<p:nvSpPr>"
        f'<p:cNvPr id="{shape_id}" name="{name}"/>'
        f'<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        f'<p:nvPr><p:ph{type_attr}{idx_attr}/></p:nvPr>'
        f"</p:nvSpPr>"
        f"<p:spPr>"
        f'<a:xfrm><a:off x="{_emu(x_in)}" y="{_emu(y_in)}"/><a:ext cx="{_emu(w_in)}" cy="{_emu(h_in)}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        f"</p:spPr>"
        f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/><a:p><a:endParaRPr lang="en-US"/></a:p></p:txBody>'
        f"</p:sp>"
    )


def _slide_layout_xml(layout_name: str, layout_type: str, shapes_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        f'type="{layout_type}" preserve="1">'
        f'<p:cSld name="{layout_name}">'
        f"<p:spTree>"
        f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f'<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        f'<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f"{shapes_xml}"
        f"</p:spTree>"
        f"</p:cSld>"
        f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
        f"</p:sldLayout>"
    )


def _build_files() -> dict[str, bytes]:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout3.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout4.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout5.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout6.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        '<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>'
        '<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>'
        '<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        "</Types>"
    )

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        "</Relationships>"
    )

    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<dc:title>LectureForge Default Template</dc:title>"
        "<dc:creator>LectureForge</dc:creator>"
        '<dcterms:created xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:created>'
        '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:modified>'
        "</cp:coreProperties>"
    )

    app_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        "<Application>LectureForge</Application>"
        "<Slides>0</Slides>"
        "</Properties>"
    )

    presentation_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'<p:sldSz cx="{SLIDE_W_EMU}" cy="{SLIDE_H_EMU}"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "<p:defaultTextStyle/>"
        "</p:presentation>"
    )

    presentation_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
        "</Relationships>"
    )

    pres_props = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentationPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )

    view_props = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:viewPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )

    table_styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'
    )

    # LectureForge WCAG-compliant theme color scheme & font scheme
    theme_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="LectureForge Theme">'
        "<a:themeElements>"
        '<a:clrScheme name="LectureForge">'
        '<a:dk1><a:srgbClr val="17212B"/></a:dk1>'
        '<a:lt1><a:srgbClr val="F7F7F2"/></a:lt1>'
        '<a:dk2><a:srgbClr val="17324D"/></a:dk2>'
        '<a:lt2><a:srgbClr val="FFFFFF"/></a:lt2>'
        '<a:accent1><a:srgbClr val="B43D0A"/></a:accent1>'
        '<a:accent2><a:srgbClr val="176B61"/></a:accent2>'
        '<a:accent3><a:srgbClr val="17324D"/></a:accent3>'
        '<a:accent4><a:srgbClr val="55606C"/></a:accent4>'
        '<a:accent5><a:srgbClr val="2A6F97"/></a:accent5>'
        '<a:accent6><a:srgbClr val="6B4E71"/></a:accent6>'
        '<a:hlink><a:srgbClr val="176B61"/></a:hlink>'
        '<a:folHlink><a:srgbClr val="55606C"/></a:folHlink>'
        "</a:clrScheme>"
        '<a:fontScheme name="LectureForge Fonts">'
        '<a:majorFont><a:latin typeface="Aptos Display"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Aptos"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
        "</a:fontScheme>"
        '<a:fmtScheme name="LectureForge Format">'
        '<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '<a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '<a:ln w="25400"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle>'
        '<a:effectStyle><a:effectLst/></a:effectStyle>'
        '<a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
        "</a:fmtScheme>"
        "</a:themeElements>"
        "<a:objectDefaults/>"
        "<a:extraClrSchemeLst/>"
        "</a:theme>"
    )

    master_shapes = (
        _placeholder_sp(2, "Title Placeholder 1", "title", 0, 0.72, 0.28, 11.2, 0.75)
        + _placeholder_sp(3, "Content Placeholder 2", "body", 1, 0.75, 1.45, 11.8, 5.1)
        + _placeholder_sp(4, "Footer Placeholder 3", "ftr", 10, 0.75, 7.10, 5.8, 0.25)
        + _placeholder_sp(5, "Slide Number Placeholder 4", "sldNum", 11, 12.15, 0.43, 0.60, 0.35)
    )

    slide_master_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld name="LectureForge Master">'
        '<p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
        "<p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f"{master_shapes}"
        "</p:spTree>"
        "</p:cSld>"
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        "<p:sldLayoutIdLst>"
        '<p:sldLayoutId id="2147483649" r:id="rId1"/>'
        '<p:sldLayoutId id="2147483650" r:id="rId2"/>'
        '<p:sldLayoutId id="2147483651" r:id="rId3"/>'
        '<p:sldLayoutId id="2147483652" r:id="rId4"/>'
        '<p:sldLayoutId id="2147483653" r:id="rId5"/>'
        '<p:sldLayoutId id="2147483654" r:id="rId6"/>'
        "</p:sldLayoutIdLst>"
        "<p:txStyles>"
        '<p:titleStyle><a:lvl1pPr><a:defRPr sz="3000" b="1"><a:solidFill><a:schemeClr val="dk2"/></a:solidFill><a:latin typeface="+mj-lt"/></a:defRPr></a:lvl1pPr></p:titleStyle>'
        '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="2000"><a:solidFill><a:schemeClr val="dk1"/></a:solidFill><a:latin typeface="+mn-lt"/></a:defRPr></a:lvl1pPr></p:bodyStyle>'
        '<p:otherStyle><a:lvl1pPr><a:defRPr sz="1400"><a:solidFill><a:schemeClr val="dk1"/></a:solidFill><a:latin typeface="+mn-lt"/></a:defRPr></a:lvl1pPr></p:otherStyle>'
        "</p:txStyles>"
        "</p:sldMaster>"
    )

    slide_master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout3.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout4.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout5.xml"/>'
        '<Relationship Id="rId6" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout6.xml"/>'
        '<Relationship Id="rId7" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        "</Relationships>"
    )

    layout_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        "</Relationships>"
    )

    layout1 = _slide_layout_xml(
        "Title Slide",
        "title",
        _placeholder_sp(2, "Title 1", "ctrTitle", 0, 0.92, 1.38, 10.90, 2.00)
        + _placeholder_sp(3, "Subtitle 2", "subTitle", 1, 0.96, 3.55, 9.70, 1.05)
        + _placeholder_sp(4, "Footer Placeholder 3", "ftr", 10, 0.96, 6.38, 9.00, 0.38)
        + _placeholder_sp(5, "Slide Number Placeholder 4", "sldNum", 11, 12.15, 0.43, 0.60, 0.35),
    )

    layout2 = _slide_layout_xml(
        "Title and Content",
        "obj",
        _placeholder_sp(2, "Title 1", "title", 0, 0.72, 0.28, 11.20, 0.75)
        + _placeholder_sp(3, "Content Placeholder 2", "body", 1, 1.12, 1.45, 10.90, 4.90)
        + _placeholder_sp(4, "Footer Placeholder 3", "ftr", 10, 0.75, 7.10, 5.80, 0.25)
        + _placeholder_sp(5, "Slide Number Placeholder 4", "sldNum", 11, 12.15, 0.43, 0.60, 0.35),
    )

    layout3 = _slide_layout_xml(
        "Section Header",
        "secHead",
        _placeholder_sp(2, "Title 1", "title", 0, 0.84, 2.10, 11.20, 1.50)
        + _placeholder_sp(3, "Text Placeholder 2", "body", 1, 0.88, 3.75, 10.40, 1.05)
        + _placeholder_sp(4, "Slide Number Placeholder 3", "sldNum", 11, 0.84, 0.70, 1.20, 0.50),
    )

    layout4 = _slide_layout_xml(
        "Two Content",
        "twoObj",
        _placeholder_sp(2, "Title 1", "title", 0, 0.72, 0.28, 11.20, 0.75)
        + _placeholder_sp(3, "Content Placeholder 2", "body", 1, 0.75, 1.48, 5.72, 4.95)
        + _placeholder_sp(4, "Content Placeholder 3", "body", 2, 6.86, 1.48, 5.72, 4.95)
        + _placeholder_sp(5, "Footer Placeholder 4", "ftr", 10, 0.75, 7.10, 5.80, 0.25)
        + _placeholder_sp(6, "Slide Number Placeholder 5", "sldNum", 11, 12.15, 0.43, 0.60, 0.35),
    )

    layout5 = _slide_layout_xml(
        "Title Only",
        "titleOnly",
        _placeholder_sp(2, "Title 1", "title", 0, 0.72, 0.28, 11.20, 0.75)
        + _placeholder_sp(3, "Footer Placeholder 2", "ftr", 10, 0.75, 7.10, 5.80, 0.25)
        + _placeholder_sp(4, "Slide Number Placeholder 3", "sldNum", 11, 12.15, 0.43, 0.60, 0.35),
    )

    layout6 = _slide_layout_xml("Blank", "blank", "")

    entries = {
        "[Content_Types].xml": content_types,
        "_rels/.rels": root_rels,
        "docProps/core.xml": core_xml,
        "docProps/app.xml": app_xml,
        "ppt/presentation.xml": presentation_xml,
        "ppt/_rels/presentation.xml.rels": presentation_rels,
        "ppt/presProps.xml": pres_props,
        "ppt/viewProps.xml": view_props,
        "ppt/tableStyles.xml": table_styles,
        "ppt/theme/theme1.xml": theme_xml,
        "ppt/slideMasters/slideMaster1.xml": slide_master_xml,
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": slide_master_rels,
        "ppt/slideLayouts/slideLayout1.xml": layout1,
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": layout_rels,
        "ppt/slideLayouts/slideLayout2.xml": layout2,
        "ppt/slideLayouts/_rels/slideLayout2.xml.rels": layout_rels,
        "ppt/slideLayouts/slideLayout3.xml": layout3,
        "ppt/slideLayouts/_rels/slideLayout3.xml.rels": layout_rels,
        "ppt/slideLayouts/slideLayout4.xml": layout4,
        "ppt/slideLayouts/_rels/slideLayout4.xml.rels": layout_rels,
        "ppt/slideLayouts/slideLayout5.xml": layout5,
        "ppt/slideLayouts/_rels/slideLayout5.xml.rels": layout_rels,
        "ppt/slideLayouts/slideLayout6.xml": layout6,
        "ppt/slideLayouts/_rels/slideLayout6.xml.rels": layout_rels,
    }
    return {name: xml.encode("utf-8") for name, xml in entries.items()}


def build_default_template(output_path: str | Path) -> Path:
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = _build_files()
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(filename=name, date_time=ZIP_FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[name])
    return dest


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    out = build_default_template(root / "compiler" / "app" / "templates" / "default_template.pptx")
    print(f"Built default template: {out} ({out.stat().st_size} bytes)")
