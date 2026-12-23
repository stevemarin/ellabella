/* <ctype.h>'s contracts, as ellabella keeps them (131): c-import reads a
   function's contract from the ACSL before its declaration, and a system
   header has none, so these are <ctype.h>'s. C 7.4p1: each takes an int
   whose value is an unsigned char's or EOF's, which is its requires; were
   cgen.py's C_PRECONDITIONS. Graded trusted: ellabella's word, not the C
   library's. ACSL as Frama-C's libc writes it (share/libc/ctype.h). */

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isalnum(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isalpha(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isblank(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int iscntrl(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isdigit(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isgraph(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int islower(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isprint(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int ispunct(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isspace(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isupper(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int isxdigit(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int tolower(int c);

/*@ requires c_uchar_or_eof: 0 <= c <= 255 || c == EOF;
    assigns \result \from c; */
int toupper(int c);
