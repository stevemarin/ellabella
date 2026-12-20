; Indentation, in nvim-treesitter's captures: the line after a `:` that ends
; a line is a block, one level in; else and elif go back to their if's.
[
  (block)
  (arguments)
  (keys)
  (list)
  (map)
  (tuple)
] @indent.begin

(elif_branch "elif" @indent.branch)
(else_branch "else" @indent.branch)
[")" "]" "}"] @indent.end @indent.branch
(string) @indent.auto
(comment) @indent.auto
