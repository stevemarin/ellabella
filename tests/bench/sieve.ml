let primes n =
  let b = Array.make n true in
  let count = ref 0 in
  for i = 2 to n - 1 do
    if b.(i) then begin
      incr count;
      let j = ref (i * i) in
      while !j < n do b.(!j) <- false; j := !j + i done
    end
  done;
  !count
let () = Printf.printf "%d\n" (primes 500000)
