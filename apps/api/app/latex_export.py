"""LaTeX 导出模块：生成试卷 PDF。

功能：
- 将文档的所有题目导出为 LaTeX 格式
- 支持数学公式渲染
- 支持配图嵌入
- 生成格式完美的 PDF 文件

服务器端渲染：
- 所有 PDF 编译在服务器端完成
- 需要安装 TeX Live (xelatex)
- 安装命令：
  - Ubuntu/Debian: sudo apt install texlive-xetex texlive-lang-chinese texlive-fonts-recommended
  - CentOS/RHEL: sudo yum install texlive-xetex texlive-ctex
  - macOS: brew install --cask mactex
"""

from __future__ import annotations

import base64
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .schemas import ProblemOut

logger = logging.getLogger(__name__)

# LaTeX 文档模板
LATEX_TEMPLATE = r"""\documentclass[12pt,a4paper]{article}
\usepackage[UTF8]{ctex}
\usepackage{amsmath,amssymb,amsthm}
\usepackage{geometry}
\usepackage{graphicx}
\usepackage{enumitem}
\usepackage{fancyhdr}
\usepackage{lastpage}
\usepackage{titlesec}
\usepackage{xcolor}
\usepackage{float}
\usepackage{caption}

% 页面设置
\geometry{left=2.5cm,right=2.5cm,top=2.5cm,bottom=2.5cm}

% 页眉页脚
\pagestyle{fancy}
\fancyhf{}
\fancyhead[L]{$TITLE$}
\fancyhead[R]{第 \thepage 页 / 共 \pageref{LastPage} 页}
\renewcommand{\headrulewidth}{0.4pt}

% 标题格式
\titleformat{\section}{\large\bfseries}{}{0em}{}
\titlespacing{\section}{0pt}{1.5em}{0.5em}

% 题目格式
\newcounter{problemcounter}
\newenvironment{problem}[1][]{%
    \refstepcounter{problemcounter}%
    \par\noindent\textbf{#1}\quad%
}{%
    \par\vspace{0.8em}%
}

% 配图格式
\newenvironment{problemfigure}{%
    \begin{figure}[H]%
    \centering%
}{%
    \end{figure}%
}

\begin{document}

\begin{center}
{\LARGE\bfseries $TITLE$}

\vspace{0.5em}
{\small 共 $PROBLEM_COUNT$ 道题目}
\end{center}

\vspace{1em}

$CONTENT$

\end{document}
"""

# 单科目模板
SECTION_TEMPLATE = r"""\section{$SECTION_NAME$}

$PROBLEMS$
"""

# 题目模板
PROBLEM_TEMPLATE = r"""\begin{problem}[$NUMBER$]
$STEM$
$FIGURES$
\end{problem}
"""

# 配图模板
FIGURE_TEMPLATE = r"""\begin{problemfigure}
\includegraphics[max width=0.8\textwidth,max height=0.3\textheight]{$IMAGE_PATH$}
\captionsetup{labelformat=empty}
\caption{\small $CAPTION$}
\end{problemfigure}
"""

# ---------------------------------------------------------------- 环境检查


def check_latex_environment() -> dict:
    """检查 LaTeX 编译环境。
    
    Returns:
        {
            "available": bool,
            "xelatex_path": str | None,
            "version": str | None,
            "error": str | None,
        }
    """
    result = {
        "available": False,
        "xelatex_path": None,
        "version": None,
        "error": None,
    }
    
    xelatex_path = shutil.which("xelatex")
    if not xelatex_path:
        result["error"] = (
            "未找到 xelatex 命令。请安装 TeX Live:\n"
            "  Ubuntu/Debian: sudo apt install texlive-xetex texlive-lang-chinese\n"
            "  CentOS/RHEL: sudo yum install texlive-xetex texlive-ctex\n"
            "  macOS: brew install --cask mactex"
        )
        return result
    
    result["xelatex_path"] = xelatex_path
    
    # 获取版本
    try:
        version_result = subprocess.run(
            [xelatex_path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if version_result.returncode == 0:
            # 提取版本号
            first_line = version_result.stdout.split('\n')[0]
            result["version"] = first_line
            result["available"] = True
        else:
            result["error"] = f"xelatex 版本检查失败: {version_result.stderr}"
    except subprocess.TimeoutExpired:
        result["error"] = "xelatex 版本检查超时"
    except Exception as e:
        result["error"] = f"xelatex 检查异常: {e}"
    
    return result


def is_latex_available() -> bool:
    """快速检查 LaTeX 是否可用。"""
    return shutil.which("xelatex") is not None


# ---------------------------------------------------------------- LaTeX 处理


def escape_latex(text: str) -> str:
    """转义 LaTeX 特殊字符，但保留数学公式。"""
    if not text:
        return ""
    
    # 保护数学环境
    math_patterns = [
        (r'\$\$(.+?)\$\$', r'@@DISPLAY@@\1@@/DISPLAY@@'),  # $$...$$
        (r'\$(.+?)\$', r'@@INLINE@@\1@@/INLINE@@'),  # $...$
        (r'\\\[(.+?)\\\]', r'@@DISPLAYBRACKET@@\1@@/DISPLAYBRACKET@@'),  # \[...\]
        (r'\\\((.+?)\\\)', r'@@INLINEBRACKET@@\1@@/INLINEBRACKET@@'),  # \(...\)
    ]
    
    protected = text
    for pattern, replacement in math_patterns:
        protected = re.sub(pattern, replacement, protected, flags=re.DOTALL)
    
    # 转义特殊字符（非数学部分）
    escape_chars = {
        '&': r'\&',
        '%': r'\%',
        '#': r'\#',
        '_': r'\_',
        '{': r'\{',
        '}': r'\}',
        '~': r'\textasciitilde{}',
        '^': r'\textasciicircum{}',
    }
    
    for char, escaped in escape_chars.items():
        # 只转义非保护区域的字符
        parts = re.split(r'(@@[A-Z]+@@.*?@@/[A-Z]+@@)', protected, flags=re.DOTALL)
        for i, part in enumerate(parts):
            if not part.startswith('@@'):
                parts[i] = part.replace(char, escaped)
        protected = ''.join(parts)
    
    # 恢复数学环境
    restore_patterns = [
        (r'@@DISPLAY@@(.+?)@@/DISPLAY@@', r'$$\1$$'),
        (r'@@INLINE@@(.+?)@@/INLINE@@', r'$\1$'),
        (r'@@DISPLAYBRACKET@@(.+?)@@/DISPLAYBRACKET@@', r'\[\1\]'),
        (r'@@INLINEBRACKET@@(.+?)@@/INLINEBRACKET@@', r'\(\1\)'),
    ]
    
    result = protected
    for pattern, replacement in restore_patterns:
        result = re.sub(pattern, replacement, result, flags=re.DOTALL)
    
    return result


def process_stem(stem: str, is_english: bool = False) -> str:
    """处理题干内容，转换为 LaTeX 格式。"""
    if not stem:
        return ""
    
    # 英语科目不需要特殊处理数学公式
    if is_english:
        # 只转义必要的字符
        result = stem.replace('&', r'\&').replace('%', r'\%').replace('#', r'\#')
        # 保留换行
        result = result.replace('\n', r'\\' + '\n')
        return result
    
    # 数学/物理：转义并保留公式
    result = escape_latex(stem)
    
    # 处理换行
    result = result.replace('\n', r'\\' + '\n')
    
    # 处理 Markdown 表格
    if '|' in result:
        lines = result.split(r'\\' + '\n')
        table_lines = []
        in_table = False
        processed_lines = []
        
        for line in lines:
            pipe_count = line.count('|')
            if pipe_count >= 2:
                if not in_table:
                    in_table = True
                    table_lines = []
                table_lines.append(line)
            else:
                if in_table:
                    # 处理累积的表格
                    latex_table = convert_markdown_table_to_latex(table_lines)
                    processed_lines.append(latex_table)
                    in_table = False
                    table_lines = []
                processed_lines.append(line)
        
        if in_table and table_lines:
            latex_table = convert_markdown_table_to_latex(table_lines)
            processed_lines.append(latex_table)
        
        result = (r'\\' + '\n').join(processed_lines)
    
    return result


def convert_markdown_table_to_latex(lines: list[str]) -> str:
    """将 Markdown 表格转换为 LaTeX tabular。"""
    if not lines:
        return ""
    
    # 解析表格
    rows = []
    for line in lines:
        line = line.strip()
        if line.startswith('|'):
            line = line[1:]
        if line.endswith('|'):
            line = line[:-1]
        cells = [cell.strip() for cell in line.split('|')]
        # 跳过分隔行
        if all(re.match(r'^:?-+:?$', cell) for cell in cells if cell):
            continue
        rows.append(cells)
    
    if not rows:
        return ""
    
    # 生成 LaTeX 表格
    num_cols = max(len(row) for row in rows)
    col_spec = '|' + 'c|' * num_cols
    
    latex_lines = [
        r'\begin{center}',
        r'\begin{tabular}{' + col_spec + '}',
        r'\hline',
    ]
    
    for i, row in enumerate(rows):
        # 补齐列数
        while len(row) < num_cols:
            row.append('')
        # 转义单元格内容
        escaped_cells = []
        for cell in row:
            # 单元格内不需要重复转义
            escaped_cells.append(cell)
        latex_lines.append(' & '.join(escaped_cells) + r' \\')
        latex_lines.append(r'\hline')
    
    latex_lines.extend([
        r'\end{tabular}',
        r'\end{center}',
    ])
    
    return '\n'.join(latex_lines)


def generate_latex_document(
    problems: list["ProblemOut"],
    title: str,
    data_dir: Path,
    temp_dir: Path,
) -> str:
    """生成 LaTeX 文档内容。"""
    # 按大题分组
    sections: dict[str, list["ProblemOut"]] = {}
    for problem in problems:
        section = problem.section or "其他"
        if section not in sections:
            sections[section] = []
        sections[section].append(problem)
    
    # 对每个分组内的题目按题号排序
    for section_problems in sections.values():
        section_problems.sort(key=lambda p: (
            int(re.search(r'\d+', p.number or '0').group()) if p.number and re.search(r'\d+', p.number) else 0
        ))
    
    # 生成内容
    content_parts = []
    is_english = problems[0].subject == "english" if problems else False
    
    for section_name, section_problems in sections.items():
        problems_latex = []
        
        for problem in section_problems:
            # 处理题干
            stem_latex = process_stem(problem.stem_latex or problem.stem_text or "", is_english)
            
            # 处理配图
            figures_latex = ""
            if problem.images:
                figure_parts = []
                for idx, image in enumerate(problem.images, 1):
                    image_path = image.image_path
                    if image_path:
                        # 复制图片到临时目录
                        src_path = data_dir / image_path
                        if src_path.exists():
                            # 生成安全的文件名
                            ext = src_path.suffix or '.png'
                            dest_name = f"img_{problem.id[:8]}_{idx}{ext}"
                            dest_path = temp_dir / dest_name
                            shutil.copy(src_path, dest_path)
                            
                            caption = image.caption or f"图 {idx}"
                            figure_latex = FIGURE_TEMPLATE.replace(
                                "$IMAGE_PATH$", dest_name
                            ).replace(
                                "$CAPTION$", escape_latex(caption)
                            )
                            figure_parts.append(figure_latex)
                
                if figure_parts:
                    figures_latex = '\n'.join(figure_parts)
            
            # 生成题目 LaTeX
            number_display = problem.number or str(problems.index(problem) + 1)
            problem_latex = PROBLEM_TEMPLATE.replace(
                "$NUMBER$", f"第{number_display}题"
            ).replace(
                "$STEM$", stem_latex
            ).replace(
                "$FIGURES$", figures_latex
            )
            problems_latex.append(problem_latex)
        
        # 生成分组 LaTeX
        section_latex = SECTION_TEMPLATE.replace(
            "$SECTION_NAME$", escape_latex(section_name)
        ).replace(
            "$PROBLEMS$", '\n'.join(problems_latex)
        )
        content_parts.append(section_latex)
    
    # 生成完整文档
    document = LATEX_TEMPLATE.replace(
        "$TITLE$", escape_latex(title)
    ).replace(
        "$PROBLEM_COUNT$", str(len(problems))
    ).replace(
        "$CONTENT$", '\n'.join(content_parts)
    )
    
    return document


def compile_latex_to_pdf(
    latex_content: str,
    temp_dir: Path,
    timeout: int = 120,
) -> bytes:
    """编译 LaTeX 为 PDF（服务器端）。
    
    Args:
        latex_content: LaTeX 源码
        temp_dir: 临时目录（包含图片）
        timeout: 编译超时时间（秒）
    
    Returns:
        PDF 文件内容
    
    Raises:
        RuntimeError: 编译失败时抛出
    """
    tex_file = temp_dir / "document.tex"
    tex_file.write_text(latex_content, encoding="utf-8")
    
    # 检查 xelatex 是否可用
    env_check = check_latex_environment()
    if not env_check["available"]:
        raise RuntimeError(env_check["error"] or "LaTeX 环境不可用")
    
    xelatex_path = env_check["xelatex_path"]
    logger.info(f"使用 xelatex: {xelatex_path}")
    
    # 编译两次以确保引用正确（页码等）
    for attempt in range(2):
        logger.info(f"LaTeX 编译第 {attempt + 1} 次...")
        try:
            result = subprocess.run(
                [
                    xelatex_path,
                    "-interaction=nonstopmode",
                    "-halt-on-error",
                    "-output-directory", str(temp_dir),
                    str(tex_file),
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=temp_dir,
                env={**os.environ, "TEXMFHOME": str(temp_dir)},  # 避免权限问题
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"LaTeX 编译超时（{timeout}秒）")
        
        if result.returncode != 0:
            # 提取错误信息
            log_file = temp_dir / "document.log"
            error_msg = "LaTeX 编译失败"
            if log_file.exists():
                log_content = log_file.read_text(encoding="utf-8", errors="ignore")
                # 提取错误行
                error_lines = []
                for line in log_content.split('\n'):
                    if line.startswith('!') or ('Error' in line and 'error' not in line.lower()):
                        error_lines.append(line.strip())
                if error_lines:
                    error_msg = "LaTeX 编译错误:\n" + '\n'.join(error_lines[:5])
            
            # 记录详细日志
            logger.error(f"LaTeX 编译失败: {error_msg}")
            logger.debug(f"stdout: {result.stdout[:1000]}")
            logger.debug(f"stderr: {result.stderr[:1000]}")
            
            raise RuntimeError(error_msg)
    
    # 读取生成的 PDF
    pdf_file = temp_dir / "document.pdf"
    if not pdf_file.exists():
        raise RuntimeError("PDF 文件生成失败：输出文件不存在")
    
    pdf_bytes = pdf_file.read_bytes()
    logger.info(f"PDF 生成成功，大小: {len(pdf_bytes)} 字节")
    
    return pdf_bytes


def export_document_to_pdf(
    problems: list["ProblemOut"],
    title: str,
    data_dir: Path,
) -> bytes:
    """导出文档为 PDF。
    
    Args:
        problems: 题目列表
        title: 文档标题
        data_dir: 数据目录（用于读取配图）
    
    Returns:
        PDF 文件内容（bytes）
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        
        # 生成 LaTeX
        latex_content = generate_latex_document(problems, title, data_dir, temp_path)
        
        # 编译为 PDF
        pdf_bytes = compile_latex_to_pdf(latex_content, temp_path)
        
        return pdf_bytes


def export_document_to_latex(
    problems: list["ProblemOut"],
    title: str,
    data_dir: Path,
) -> tuple[str, dict[str, bytes]]:
    """导出文档为 LaTeX 源码和图片。
    
    Args:
        problems: 题目列表
        title: 文档标题
        data_dir: 数据目录
    
    Returns:
        (LaTeX 源码, {图片文件名: 图片内容})
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        
        # 生成 LaTeX
        latex_content = generate_latex_document(problems, title, data_dir, temp_path)
        
        # 收集图片
        images: dict[str, bytes] = {}
        for img_file in temp_path.glob("img_*"):
            images[img_file.name] = img_file.read_bytes()
        
        return latex_content, images
