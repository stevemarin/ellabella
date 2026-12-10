/* A C header for experiment 41: a type the C program already has. */
#ifndef PACKET_H
#define PACKET_H
struct pkt {
  int src_port;
  int dst_port;
  long len;
  _Bool urgent;
  const char *note;
};
#endif
