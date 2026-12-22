let rec escapes cr ci zr zi k =
  if k = 100 then 0
  else if zr *. zr +. zi *. zi > 4.0 then 1
  else escapes cr ci (zr *. zr -. zi *. zi +. cr) (2.0 *. zr *. zi +. ci) (k + 1)
let () =
  let acc = ref 0 in
  for y = 0 to 399 do
    for x = 0 to 399 do
      acc := !acc + escapes (float_of_int x /. 200.0 -. 1.5) (float_of_int y /. 200.0 -. 1.0) 0.0 0.0 0
    done
  done;
  Printf.printf "%d\n" !acc
