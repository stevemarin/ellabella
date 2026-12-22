let w = Array.init 1000000 (fun i -> i)
let rec total i n acc = if i = n then acc else total (i + 1) n (acc + w.(i))
let rec times k acc = if k = 0 then acc else times (k - 1) (acc + total 0 1000000 0)
let () = Printf.printf "%d\n" (times 50 0)
