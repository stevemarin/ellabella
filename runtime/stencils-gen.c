/* stencils-gen.c: runtime/stencils.c's object file to the C runtime/eb.c holds
   (122): each stencil's machine code, and its holes, the relocations the
   copy-and-patch tier fills. x86-64 ELF only; built and run by
   `make stencils`:

     clang -O2 -mcmodel=large -fno-pic ... -c runtime/stencils.c -o build/stencils.o
     cc -o build/stencils-gen runtime/stencils-gen.c
     build/stencils-gen build/stencils.o > build/stencils.h, which make stencils puts in runtime/eb.c

   A stencil is a function st_NAME in its own section (.ltext.st_NAME, from
   -ffunction-sections under the large code model). Its relocations must all
   be R_X86_64_64 against a hole (H_A ... H_ELSE): anything else (a constant
   in .rodata, a call by PC-relative address) is an error here, not a wrong
   patch later. */
#include <elf.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *holes[] = {"H_A", "H_B", "H_C", "H_D", "H_K", "H_FN", "H_NEXT", "H_ELSE"};

static void die(const char *m, const char *x) {
  fprintf(stderr, "stencils-gen: %s%s\n", m, x ? x : "");
  exit(1);
}

int main(int argc, char **argv) {
  if (argc != 2) die("usage: stencils-gen stencils.o", 0);
  FILE *in = fopen(argv[1], "rb");
  if (!in) die("can't open ", argv[1]);
  fseek(in, 0, SEEK_END);
  long size = ftell(in);
  fseek(in, 0, SEEK_SET);
  unsigned char *o = malloc((size_t)size);
  if (!o || fread(o, 1, (size_t)size, in) != (size_t)size) die("can't read ", argv[1]);
  fclose(in);
  Elf64_Ehdr *eh = (Elf64_Ehdr *)o;
  if (memcmp(eh->e_ident, ELFMAG, SELFMAG) || eh->e_ident[EI_CLASS] != ELFCLASS64 || eh->e_machine != EM_X86_64 ||
      eh->e_type != ET_REL)
    die("not an x86-64 relocatable ELF file: ", argv[1]);
  Elf64_Shdr *sh = (Elf64_Shdr *)(o + eh->e_shoff);
  const char *shstr = (const char *)o + sh[eh->e_shstrndx].sh_offset;
  Elf64_Sym *syms = 0;
  const char *strtab = 0;
  long nsyms = 0;
  for (int i = 0; i < eh->e_shnum; i++)
    if (sh[i].sh_type == SHT_SYMTAB) {
      syms = (Elf64_Sym *)(o + sh[i].sh_offset);
      nsyms = (long)(sh[i].sh_size / sizeof(Elf64_Sym));
      strtab = (const char *)o + sh[sh[i].sh_link].sh_offset;
    }
  if (!syms) die("no symbol table", 0);
  printf("/* written by runtime/stencils-gen.c from runtime/stencils.c (make stencils): do not edit.\n"
         "   Each stencil's x86-64 code, and its holes: (offset, hole, addend), the hole one of\n"
         "   A B C D K FN NEXT ELSE (0-7), patched with an absolute 64-bit value. */\n");
  int count = 0;
  char names[64][32];
  for (int i = 0; i < eh->e_shnum; i++) {
    const char *sname = shstr + sh[i].sh_name;
    if (strncmp(sname, ".ltext.st_", 10) != 0 || sh[i].sh_type != SHT_PROGBITS) continue;
    const char *name = sname + 10;
    if (count == 64 || strlen(name) >= 32) die("too many stencils, or a long name: ", name);
    strcpy(names[count], name);
    printf("static const unsigned char eb_stc_%s[] = {", name);
    for (unsigned long k = 0; k < sh[i].sh_size; k++)
      printf("%s%s0x%02x", k ? "," : "", k % 16 ? "" : "\n  ", o[sh[i].sh_offset + k]);
    printf("};\nstatic const eb_hole eb_sth_%s[] = {", name);
    int nh = 0;
    for (int r = 0; r < eh->e_shnum; r++) {
      if (sh[r].sh_type == SHT_REL) die("REL relocations (want RELA) for ", name);
      if (sh[r].sh_type != SHT_RELA || (int)sh[r].sh_info != i) continue;
      Elf64_Rela *rs = (Elf64_Rela *)(o + sh[r].sh_offset);
      for (unsigned long k = 0; k < sh[r].sh_size / sizeof(Elf64_Rela); k++) {
        long si = (long)ELF64_R_SYM(rs[k].r_info);
        if (si >= nsyms) die("a bad symbol in ", name);
        const char *target = strtab + syms[si].st_name;
        int h = -1;
        for (int j = 0; j < 8; j++)
          if (strcmp(target, holes[j]) == 0) h = j;
        if (ELF64_R_TYPE(rs[k].r_info) != R_X86_64_64 || h < 0) {
          fprintf(stderr, "stencils-gen: %s: relocation type %ld against %s\n", name, (long)ELF64_R_TYPE(rs[k].r_info),
                  target);
          exit(1);
        }
        printf("%s{%lu, %d, %ld}", nh++ ? ", " : "", (unsigned long)rs[k].r_offset, h, (long)rs[k].r_addend);
      }
    }
    printf("%s};\n", nh ? "" : "{0, -1, 0}");
    printf("#define EB_STN_%s %d\n", name, nh);
    count++;
  }
  printf("enum {");
  for (int i = 0; i < count; i++) printf("%s EB_ST_%s", i ? "," : "", names[i]);
  printf(", EB_ST_COUNT };\nstatic const eb_stencil eb_stencils[] = {\n");
  for (int i = 0; i < count; i++)
    printf("  {\"%s\", eb_stc_%s, sizeof eb_stc_%s, eb_sth_%s, EB_STN_%s},\n", names[i], names[i], names[i], names[i],
           names[i]);
  printf("};\n");
  return 0;
}
