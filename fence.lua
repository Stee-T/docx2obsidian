-- Force fenced code blocks and tag them with a language so Obsidian
-- syntax-highlights them. The language comes from the DOCX2MD_CODE_LANG
-- environment variable (exported by convert_all.py from the config; default
-- 'python'). Set it to the empty string to leave blocks untagged.
local lang = os.getenv("DOCX2MD_CODE_LANG") or "python"
function CodeBlock(el)
  if #el.classes == 0 and lang ~= "" then el.classes = {lang} end
  return el
end
